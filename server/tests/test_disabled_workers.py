"""Disabled workers: one worker shut out of all work on the instance, with a reason.

Approvers disable any worker; its owner, their own. Only the level that disabled a
worker re-enables it, and nothing re-enables it by itself. The worker learns at its
next report, bench or Batch request, stops as for a pause, keeping the pairs it
already reported, and then asks again about every 5 minutes. Results are never
touched.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

from stub_engine import DEFAULT_BENCH

from conftest import PATCH_BENCH, drawn_pairs, raw_worker, setup_test

if TYPE_CHECKING:
    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance, RawWorker, StartWorker

THREADS = 4
# A disabled worker asks again about every 5 minutes, give or take its jitter.
POLL_SECONDS = (240, 360)


async def _worker_id(instance: Instance) -> str:
    [row] = (await instance.client.get("/api/v1/workers")).json()["items"]
    return row["id"]


async def _disable(
    browser: httpx2.AsyncClient, worker_id: str, reason: str = "flaky RAM"
) -> httpx2.Response:
    return await browser.post(f"/api/v1/workers/{worker_id}/disable", json={"reason": reason})


async def _enable(browser: httpx2.AsyncClient, worker_id: str) -> httpx2.Response:
    return await browser.post(f"/api/v1/workers/{worker_id}/enable")


async def _offer(worker: RawWorker) -> dict:
    response = await worker.client.post("/worker/batch")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def test_a_worker_disabled_mid_batch_stops_at_its_next_report_keeping_reported_pairs(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await worker.report(batch["id"], **drawn_pairs("0-9", 10))
        disabled = await _disable(instance.client, await _worker_id(instance))
        reply = await worker.report(batch["id"], **drawn_pairs("0-11", 12))
        late = await worker.report(batch["id"], **drawn_pairs("0-13", 14))
        offer = await _offer(worker)

    assert disabled.status_code == HTTPStatus.OK, disabled.text
    assert reply.status_code == HTTPStatus.OK
    assert reply.json()["action"] == "stop"
    assert reply.json()["disabled"] == {"by": "ada", "reason": "flaky RAM"}
    # The report that carried the stop counts; the Batch's lease ended with it.
    assert late.status_code == HTTPStatus.GONE
    assert offer["batch"] is None
    assert offer["disabled"] == {"by": "ada", "reason": "flaky RAM"}
    assert POLL_SECONDS[0] <= offer["retry_after"] <= POLL_SECONDS[1]
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["results"]["pentanomial"] == [0, 0, 12, 0, 0]


async def test_a_worker_disabled_while_it_builds_is_told_to_stop_at_its_bench(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        await _disable(instance.client, await _worker_id(instance))
        slots = batch["concurrency"]
        reply = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={
                "dev": {"nodes": [PATCH_BENCH] * slots, "nps": [1e6] * slots},
                "base": {"nodes": [DEFAULT_BENCH] * slots, "nps": [1e6] * slots},
            },
        )
        late = await worker.report(batch["id"], **drawn_pairs("", 0))

    assert reply.status_code == HTTPStatus.OK, reply.text
    assert reply.json() == {
        "action": "stop",
        "nps_factor": None,
        "disabled": {"by": "ada", "reason": "flaky RAM"},
    }
    assert late.status_code == HTTPStatus.GONE


async def test_a_re_enabled_worker_resumes_work_with_the_pairs_its_batch_gave_back(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        worker_id = await _worker_id(instance)
        await _disable(instance.client, worker_id)
        await worker.report(batch["id"], **drawn_pairs("0-11", 12))
        # Nothing re-enables it by itself, however long it waits.
        instance.clock.advance(timedelta(days=7))
        still = await _offer(worker)
        enabled = await _enable(instance.client, worker_id)
        again = await worker.request_batch()

    assert still["disabled"] is not None
    assert enabled.status_code == HTTPStatus.OK, enabled.text
    assert enabled.json()["disabled"] is None
    assert again is not None
    assert again["pair_start"] == 12  # noqa: PLR2004  # the first pair not reported


async def _members_worker(instance: Instance) -> tuple[httpx2.AsyncClient, str]:
    """Bob, a member, signed in, and the ID of a worker that connected with his token."""
    bob = await instance.join("bob")
    token = (await bob.post("/api/v1/worker-tokens", json={"label": "bob's"})).json()["token"]
    async with raw_worker(instance, token, THREADS):
        pass
    return bob, await _worker_id(instance)


async def test_an_owner_disables_and_re_enables_their_own_worker(instance: Instance) -> None:
    await instance.create_first_admin()
    bob, worker_id = await _members_worker(instance)

    disabled = await _disable(bob, worker_id, "taking it home")
    enabled = await _enable(bob, worker_id)

    assert disabled.status_code == HTTPStatus.OK, disabled.text
    assert {k: disabled.json()["disabled"][k] for k in ("by", "reason", "level")} == {
        "by": "bob",
        "reason": "taking it home",
        "level": "owner",
    }
    assert enabled.status_code == HTTPStatus.OK, enabled.text
    assert enabled.json()["disabled"] is None


async def test_a_member_may_not_disable_or_re_enable_someone_elses_worker(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    bob, worker_id = await _members_worker(instance)
    carol = await instance.join("carol")

    refused = await _disable(carol, worker_id)
    await _disable(bob, worker_id)
    not_carols = await _enable(carol, worker_id)

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert refused.json()["type"] == "disable-forbidden"
    assert not_carols.status_code == HTTPStatus.FORBIDDEN
    assert not_carols.json()["type"] == "enable-forbidden"


async def test_disabling_twice_or_enabling_an_enabled_worker_is_a_conflict(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    bob, worker_id = await _members_worker(instance)

    not_disabled = await _enable(bob, worker_id)
    await _disable(bob, worker_id)
    twice = await _disable(bob, worker_id)

    assert not_disabled.status_code == HTTPStatus.CONFLICT
    assert not_disabled.json()["type"] == "worker-not-disabled"
    assert twice.status_code == HTTPStatus.CONFLICT
    assert twice.json()["type"] == "worker-already-disabled"


async def test_only_an_approver_re_enables_a_worker_an_approver_disabled(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    bob, worker_id = await _members_worker(instance)
    approver = await instance.join("dana", role="approver")

    await _disable(bob, worker_id, "taking it home")
    # An approver may disable over its owner's, so the owner can't undo it.
    escalated = await _disable(approver, worker_id, "flaky RAM")
    page = (await bob.get(f"/api/v1/workers/{worker_id}")).json()
    owner_refused = await _enable(bob, worker_id)
    enabled = await _enable(approver, worker_id)

    assert escalated.status_code == HTTPStatus.OK, escalated.text
    assert escalated.json()["disabled"]["level"] == "approver"
    assert (page["may_disable"], page["may_enable"]) == (False, False)
    assert owner_refused.status_code == HTTPStatus.FORBIDDEN
    assert owner_refused.json()["type"] == "enable-forbidden"
    assert enabled.status_code == HTTPStatus.OK, enabled.text


async def test_an_approver_may_not_undo_an_owners_disable(instance: Instance) -> None:
    await instance.create_first_admin()
    bob, worker_id = await _members_worker(instance)

    await _disable(bob, worker_id, "taking it home")
    page = (await instance.client.get(f"/api/v1/workers/{worker_id}")).json()
    refused = await _enable(instance.client, worker_id)

    assert (page["may_disable"], page["may_enable"]) == (True, False)
    assert refused.status_code == HTTPStatus.FORBIDDEN


async def test_a_reason_is_required(instance: Instance) -> None:
    await instance.create_first_admin()
    _, worker_id = await _members_worker(instance)

    response = await _disable(instance.client, worker_id, "   ")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT


async def test_disabling_and_enabling_are_audit_logged(instance: Instance) -> None:
    await instance.create_first_admin()
    _, worker_id = await _members_worker(instance)

    await _disable(instance.client, worker_id)
    await _enable(instance.client, worker_id)
    entries = (await instance.client.get("/api/v1/audit")).json()["items"]

    logged = [
        (e["action"], e["actor"], e["subject_id"], e["details"])
        for e in entries
        if e["action"].startswith("worker.") and e["action"] != "worker.registered"
    ]
    assert logged == [
        ("worker.enabled", "ada", worker_id, {"reason": "flaky RAM", "level": "approver"}),
        ("worker.disabled", "ada", worker_id, {"reason": "flaky RAM", "level": "approver"}),
    ]


async def test_disabled_workers_have_a_section_of_their_own_and_show_why(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await worker.report(batch["id"], **drawn_pairs("0-1", 2))
        await _disable(instance.client, await _worker_id(instance))
        sections = {
            section: (
                await instance.client.get("/api/v1/workers", params={"section": section})
            ).json()["items"]
            for section in ("active", "disabled", "offline")
        }
        # Offline, it stays in the Disabled section.
        instance.clock.advance(timedelta(minutes=10))
        offline = await instance.client.get("/api/v1/workers", params={"section": "offline"})
        later = await instance.client.get("/api/v1/workers", params={"section": "disabled"})
        test_workers = await instance.client.get(f"/api/v1/tests/{test_id}/workers")

    assert sections["active"] == []
    assert sections["offline"] == []
    [row] = sections["disabled"]
    assert row["state"] == "playing"  # until its next report tells it
    assert {k: row["disabled"][k] for k in ("by", "reason", "level")} == {
        "by": "ada",
        "reason": "flaky RAM",
        "level": "approver",
    }
    assert offline.json()["items"] == []
    assert [w["state"] for w in later.json()["items"]] == ["offline"]
    [shown] = test_workers.json()["workers"]
    assert shown["disabled"]["reason"] == "flaky RAM"


async def test_the_test_form_doesnt_count_a_disabled_worker(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, THREADS):
        await _disable(instance.client, await _worker_id(instance))
        response = await instance.client.get(
            "/api/v1/workers/eligibility", params={"engine": "stub"}
        )

    found = response.json()
    assert (found["active"], found["qualifying"]) == (1, 0)
    [worker] = found["workers"]
    assert worker["unmet"] == [{"requirement": "disabled", "detail": "Disabled by ada: flaky RAM"}]


async def test_a_disabled_worker_polls_every_5_minutes_saying_who_disabled_it_and_why(
    instance: Instance, start_worker: StartWorker
) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=1) as worker:
        await _disable(instance.client, await _worker_id(instance))
        wait = await worker.work_once()

    assert wait is not None
    assert POLL_SECONDS[0] <= wait <= POLL_SECONDS[1]
    assert "disabled by ada: flaky RAM" in instance.caplog.text
