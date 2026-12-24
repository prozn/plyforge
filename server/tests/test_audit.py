"""The audit log and each test's History.

One instance-wide audit log, which approvers and admins read, records who changed what.
A test's History lists the entries about that test, for everyone who can see it.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2

from conftest import PASSWORD, PATCH_BENCH, draft, drawn_pairs, raw_worker, setup_test

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance, RawWorker


async def _history(instance: Instance, test_id: int) -> list[dict]:
    response = await instance.client.get(f"/api/v1/tests/{test_id}/audit")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()["items"]


def _brief(entries: list[dict]) -> list[tuple[str, str | None]]:
    return [(entry["action"], entry["actor"]) for entry in entries]


async def test_a_tests_history_lists_its_creation_pause_and_resume_newest_first(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)
    created_at = instance.clock.now()
    instance.clock.advance(timedelta(minutes=5))
    await instance.client.post(f"/api/v1/tests/{test_id}/pause")
    instance.clock.advance(timedelta(minutes=5))
    await instance.client.post(f"/api/v1/tests/{test_id}/resume")

    history = await _history(instance, test_id)

    assert _brief(history) == [
        ("test.resumed", "ada"),
        ("test.paused", "ada"),
        ("test.created", "ada"),
    ]
    assert history[-1]["at"] == created_at.isoformat().replace("+00:00", "Z")
    assert history[-1]["subject_type"] == "test"
    assert history[-1]["subject_id"] == str(test_id)


async def test_a_tests_creation_records_its_title(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    untitled, _ = await setup_test(instance, stub_engine, games=200)
    response = await instance.client.post(
        "/api/v1/tests",
        json=draft({"dev_ref": "patch", "base_ref": "main", "title": "Faster movegen"}),
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    titled = response.json()["id"]

    [created] = await _history(instance, titled)
    [plain] = await _history(instance, untitled)

    assert created["details"]["title"] == "Faster movegen"
    assert "title" not in plain["details"]


async def _log(browser: httpx2.AsyncClient, **params: str | list[str]) -> dict:
    response = await browser.get("/api/v1/audit", params=params)
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def test_the_log_shows_changes_to_other_peoples_tests_but_not_an_authors_own(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    created = await bob.post(
        "/api/v1/tests",
        json=draft(
            {
                "engine": "stub",
                "dev_ref": "patch",
                "base_ref": "main",
                "tc": "10+0.1",
                "games": 200,
            }
        ),
    )
    test_id = created.json()["id"]
    await bob.post(f"/api/v1/tests/{test_id}/pause")
    await instance.client.post(f"/api/v1/tests/{test_id}/resume")

    log = await _log(instance.client, subject_type="test")

    assert _brief(log["items"]) == [("test.resumed", "ada")]
    assert log["items"][0]["subject_label"] == "stub patch vs main"
    assert _brief(await _history(instance, test_id)) == [
        ("test.resumed", "ada"),
        ("test.paused", "bob"),
        ("test.created", "bob"),
    ]


async def test_a_priority_change_is_logged_with_its_old_and_new_value(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)

    await instance.client.patch(f"/api/v1/tests/{test_id}", json={"priority": 5})
    await instance.client.patch(f"/api/v1/tests/{test_id}", json={"throughput": 150})

    [edit] = (await _log(instance.client, action="test.edited"))["items"]
    assert edit["details"] == {"priority": {"from": 0, "to": 5}}
    assert edit["actor"] == "ada"
    # The author's own throughput change is the test's business, so only its History has it.
    history = await _history(instance, test_id)
    assert [entry["details"] for entry in history[:2]] == [
        {"throughput": {"from": 100, "to": 150}},
        {"priority": {"from": 0, "to": 5}},
    ]


async def test_only_approvers_and_admins_read_the_log(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)
    member = await instance.join("bob")
    approver = await instance.join("cat", role="approver")

    refused = await member.get("/api/v1/audit")
    allowed = await approver.get("/api/v1/audit")
    history = await member.get(f"/api/v1/tests/{test_id}/audit")

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert refused.json()["type"] == "approver-only"
    assert allowed.status_code == HTTPStatus.OK
    # Everyone who can see a test sees its History.
    assert history.status_code == HTTPStatus.OK


async def test_deleting_a_test_logs_a_snapshot_of_it_since_nothing_else_survives(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)
    async with raw_worker(instance, token, threads=4) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await worker.report(batch["id"], **drawn_pairs("0-9", 10))
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    instance.clock.advance(timedelta(hours=1))

    deleted = await instance.client.delete(f"/api/v1/tests/{test_id}")

    assert deleted.status_code == HTTPStatus.NO_CONTENT
    [entry] = (await _log(instance.client, action="test.deleted"))["items"]
    assert entry["actor"] == "ada"
    assert entry["at"] == instance.clock.now().isoformat().replace("+00:00", "Z")
    assert entry["subject_id"] == str(test_id)
    snapshot = entry["details"]
    assert snapshot["id"] == test_id
    assert snapshot["type"] == "fixed_games"
    assert snapshot["engine"] == "stub"
    assert snapshot["author"] == "ada"
    assert snapshot["state"] == "running"
    assert snapshot["dev"] == test["dev"]
    assert snapshot["base"] == test["base"]
    assert snapshot["verdict"] is None
    assert snapshot["results"]["pentanomial"] == [0, 0, 10, 0, 0]
    assert snapshot["stats"]["elo"] == test["stats"]["elo"]
    # Its History went with it, but the log keeps every entry about it.
    assert (
        await instance.client.get(f"/api/v1/tests/{test_id}/audit")
    ).status_code == HTTPStatus.NOT_FOUND


async def test_the_log_keeps_changes_to_a_deleted_test_made_by_others(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    created = await bob.post(
        "/api/v1/tests",
        json=draft(
            {
                "engine": "stub",
                "dev_ref": "patch",
                "base_ref": "main",
                "tc": "10+0.1",
                "games": 200,
            }
        ),
    )
    test_id = created.json()["id"]
    await bob.post(f"/api/v1/tests/{test_id}/pause")
    await instance.client.post(f"/api/v1/tests/{test_id}/resume")
    await bob.delete(f"/api/v1/tests/{test_id}")

    log = await _log(instance.client, subject_type="test", subject_id=str(test_id))

    assert _brief(log["items"]) == [("test.deleted", "bob"), ("test.resumed", "ada")]


async def _bench_wrong(worker: RawWorker) -> None:
    """Take a Batch and bench it at the wrong node count, which Blocks the worker."""
    batch = await worker.request_batch(bench=False)
    assert batch is not None
    wrong = {"nodes": [111] * 4, "nps": [1e6] * 4}
    reply = await worker.client.post(
        f"/worker/batch/{batch['id']}/bench", json={"dev": wrong, "base": wrong}
    )
    assert reply.json()["action"] == "stop"


async def test_history_shows_a_worker_blocked_by_the_instance_and_let_back(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, threads=4) as worker:
        await _bench_wrong(worker)
        workers = (await instance.client.get(f"/api/v1/tests/{test_id}/workers")).json()
        worker_id = workers["workers"][0]["id"]
        await instance.client.post(f"/api/v1/tests/{test_id}/workers/{worker_id}/retry")
        await _bench_wrong(worker)
        await worker.restart()

    history = await _history(instance, test_id)

    assert _brief(history[:4]) == [
        ("test.worker_unblocked", None),
        ("test.worker_blocked", None),
        ("test.worker_unblocked", "ada"),
        ("test.worker_blocked", None),
    ]
    assert history[3]["details"] == {
        "worker_id": worker_id,
        "worker": "box-1",
        "reason": "bench_mismatch",
    }
    assert history[0]["details"] == {"worker_id": worker_id, "worker": "box-1", "by": "restart"}
    assert history[1]["details"]["reason"] == "bench_mismatch"
    assert history[2]["details"] == {"worker_id": worker_id, "worker": "box-1", "by": "retry"}
    # The instance's own doings on an author's test stay out of the log.
    assert (await _log(instance.client, subject_type="test"))["items"] == []


async def test_history_shows_the_verdict_the_instance_gave(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    created = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {
                "type": "sprt",
                "engine": "stub",
                "dev_ref": "patch",
                "base_ref": "main",
                "tc": "10+0.1",
                "sprt": {"elo0": 0, "elo1": 100},
            }
        ),
    )
    test_id = created.json()["id"]
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=4) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        # Twenty pairs, half of them Dev winning both games: enough to pass.
        await worker.report(
            batch["id"],
            finished="0-19",
            pentanomial=[0, 0, 10, 0, 10],
            wins=20,
            losses=0,
            draws=20,
            endings={"normal": 40},
        )

    [verdict, _] = await _history(instance, test_id)
    assert verdict["action"] == "test.verdict"
    assert verdict["actor"] is None
    assert {key: verdict["details"][key] for key in ("verdict", "pairs")} == {
        "verdict": "passed",
        "pairs": 20,
    }


async def test_history_shows_a_test_finished_by_its_last_pair(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=20)

    async with raw_worker(instance, token, threads=4) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await worker.report(batch["id"], **drawn_pairs("0-9", 10))

    [finished, _] = await _history(instance, test_id)
    assert _brief([finished]) == [("test.finished", None)]
    assert finished["details"] == {"pairs": 10}


def _subjects(entries: list[dict]) -> list[tuple[str, str | None, str | None]]:
    return [(entry["action"], entry["actor"], entry["subject_label"]) for entry in entries]


async def test_invites_and_joining_by_one_are_logged(instance: Instance) -> None:
    await instance.create_first_admin()
    revoked = await instance.client.post("/api/v1/invites", json={"role": "approver"})
    await instance.client.delete(f"/api/v1/invites/{revoked.json()['id']}")
    await instance.join("bob", role="approver")

    log = await _log(instance.client)

    assert _subjects(log["items"]) == [
        ("user.registered", "bob", "bob"),
        ("invite.created", "ada", "approver"),
        ("invite.revoked", "ada", "approver"),
        ("invite.created", "ada", "approver"),
        ("user.registered", "ada", "ada"),
    ]
    invite_id = log["items"][1]["subject_id"]
    assert log["items"][0]["details"] == {
        "via": "invite",
        "invite_id": int(invite_id),
        "role": "approver",
        "datagen_permission": False,
        "github": False,
    }
    assert log["items"][-1]["details"] == {
        "via": "setup",
        "role": "admin",
        "datagen_permission": False,
        "github": False,
    }


async def test_registrations_approvals_and_role_changes_are_logged(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.open_registration()
    for name in ("bob", "cat"):
        browser = await instance.browser()
        await browser.post("/auth/register", json={"username": name, "password": PASSWORD})
    users = "/api/v1/users"
    await instance.client.patch(f"{users}/bob", json={"status": "active"})
    await instance.client.patch(f"{users}/bob", json={"role": "approver"})
    await instance.client.patch(f"{users}/bob", json={"status": "deactivated"})
    await instance.client.patch(f"{users}/bob", json={"status": "active"})
    await instance.client.post(f"{users}/bob/password-reset")
    await instance.client.delete(f"{users}/cat")

    log = await _log(instance.client, subject_type="user")

    assert _subjects(log["items"]) == [
        ("user.rejected", "ada", "cat"),
        ("user.password_reset_created", "ada", "bob"),
        ("user.reactivated", "ada", "bob"),
        ("user.deactivated", "ada", "bob"),
        ("user.role_changed", "ada", "bob"),
        ("user.approved", "ada", "bob"),
        ("user.registered", "cat", "cat"),
        ("user.registered", "bob", "bob"),
        ("user.registered", "ada", "ada"),
    ]
    assert log["items"][4]["details"] == {"role": {"from": "member", "to": "approver"}}
    assert log["items"][-2]["details"] == {
        "via": "open",
        "role": "member",
        "datagen_permission": False,
        "github": False,
    }
    # A rejected account is deleted; its entries keep it by name, and find it by name.
    assert log["items"][6]["actor"] == "cat"
    by_cat = await _log(instance.client, actor="cat")
    assert _subjects(by_cat["items"]) == [("user.registered", "cat", "cat")]


async def test_instance_settings_are_logged_with_secrets_marked_set_never_shown(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await instance.enable_github()

    [entry] = (await _log(instance.client, action="instance.settings_changed"))["items"]

    assert entry["actor"] == "ada"
    assert entry["subject_type"] == "instance"
    assert entry["details"] == {
        "github_sign_in": {"from": False, "to": True},
        "github_client_id": {"from": None, "to": instance.github.client_id},
        "github_client_secret": "set",
    }
    assert instance.github.client_secret not in str(entry)


async def test_engines_tokens_and_workers_are_logged(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    token = await instance.new_worker_token(label="home lab")
    async with raw_worker(instance, token["token"], threads=4) as worker:
        await worker.restart()
    [worker_row] = (await instance.client.get("/api/v1/workers/eligibility?engine=stub")).json()[
        "workers"
    ]
    await instance.client.put(
        f"/api/v1/workers/{worker_row['id']}/pins", json={"engines": ["stub"]}
    )

    log = await _log(instance.client)

    assert _subjects(log["items"][:4]) == [
        ("worker.pins_changed", "ada", "box-1"),
        ("worker.registered", "ada", "box-1"),
        ("worker_token.created", "ada", "home lab"),
        ("engine.created", "ada", "stub"),
    ]
    assert log["items"][0]["details"] == {"engines": {"from": [], "to": ["stub"]}}
    # A restart is no new worker.
    assert log["items"][1]["details"] == {"token": "home lab"}
    assert log["items"][3]["details"]["repo_url"] == stub_engine.url


async def test_the_log_is_paged_and_filtered_by_actor_and_action(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob", role="admin")
    for role in ("member", "approver"):
        await bob.post("/api/v1/invites", json={"role": role})

    by_bob = await _log(instance.client, actor="BOB")
    invites = await _log(
        instance.client, action=["invite.created", "invite.revoked"], limit="2", offset="1"
    )

    assert _subjects(by_bob["items"]) == [
        ("invite.created", "bob", "approver"),
        ("invite.created", "bob", "member"),
        ("user.registered", "bob", "bob"),
    ]
    # Three in all: ada's Invite for bob, and bob's two.
    assert {"total": invites["total"], "items": _subjects(invites["items"])} == {
        "total": 3,
        "items": [("invite.created", "bob", "member"), ("invite.created", "ada", "admin")],
    }


async def test_a_long_test_label_is_cut_to_fit_rather_than_fail_the_change(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    dev, base = "d" * 250, "b" * 250
    stub_engine.commit(bench=PATCH_BENCH + 1, message="Long", branch=dev)
    stub_engine.commit(bench=PATCH_BENCH + 2, message="Long", branch=base)

    test = await instance.create_test("stub", dev_ref=dev, base_ref=base)
    paused = await instance.client.post(f"/api/v1/tests/{test['id']}/pause")

    assert paused.status_code == HTTPStatus.OK, paused.text
    labels = [entry["subject_label"] for entry in await _history(instance, test["id"])]
    assert labels == [labels[0]] * 2
    # The first 255 characters, which is all the column holds.
    assert labels[0] == f"stub {dev} vs {base}"[:255]


async def test_entries_are_listed_by_when_they_happened(instance: Instance) -> None:
    """Two requests can take their time in one order and commit in the other."""
    await instance.create_first_admin()
    instance.clock.advance(timedelta(minutes=10))
    await instance.client.post("/api/v1/invites", json={"role": "member"})
    instance.clock.advance(timedelta(minutes=-5))
    await instance.client.post("/api/v1/invites", json={"role": "approver"})

    log = await _log(instance.client, subject_type="invite")

    assert [entry["subject_label"] for entry in log["items"]] == ["member", "approver"]


async def test_using_a_password_reset_link_is_logged(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.join("bob")
    made = await instance.client.post("/api/v1/users/bob/password-reset")
    token = httpx2.URL(made.json()["link"]).params["token"]
    browser = await instance.browser()

    used = await browser.post(
        "/auth/password-reset", json={"token": token, "password": "a new password"}
    )

    assert used.status_code == HTTPStatus.OK, used.text
    [entry] = (await _log(instance.client, action="user.password_reset_used"))["items"]
    assert _subjects([entry]) == [("user.password_reset_used", "bob", "bob")]
    assert "a new password" not in str(entry)


async def test_changing_a_password_is_logged(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    changed = await bob.post(
        "/auth/password", json={"current_password": PASSWORD, "new_password": "a new password"}
    )

    assert changed.status_code == HTTPStatus.OK, changed.text
    [entry] = (await _log(instance.client, action="user.password_changed"))["items"]
    assert _subjects([entry]) == [("user.password_changed", "bob", "bob")]
    assert PASSWORD not in str(entry)
    assert "a new password" not in str(entry)


async def test_linking_and_unlinking_github_is_logged(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    grace = await instance.join("grace")

    await instance.github_link(grace, "gracehopper")
    await grace.delete("/auth/github")

    log = await _log(instance.client, subject_type="user", actor="grace")
    assert _subjects(log["items"][:2]) == [
        ("user.github_unlinked", "grace", "grace"),
        ("user.github_linked", "grace", "grace"),
    ]
    assert [entry["details"] for entry in log["items"][:2]] == [
        {"github": "gracehopper"},
        {"github": "gracehopper"},
    ]


async def test_a_change_made_with_a_write_token_is_logged_with_its_label(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main")
    vic = await instance.join("vic", role="approver")
    token = await vic.post("/api/v1/api-tokens", json={"label": "nightly", "scope": "write"})

    async with httpx2.AsyncClient(
        transport=instance.transport,
        base_url=instance.url,
        headers={"Authorization": f"Bearer {token.json()['token']}"},
    ) as script:
        paused = await script.post(f"/api/v1/tests/{test['id']}/pause")

    assert paused.status_code == HTTPStatus.OK, paused.text
    [entry] = (await _log(instance.client, action="test.paused"))["items"]
    assert (entry["actor"], entry["token_label"]) == ("vic", "nightly")


async def test_creating_and_revoking_api_tokens_is_logged(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    token = await bob.post("/api/v1/api-tokens", json={"label": "ci", "scope": "read"})
    await instance.client.delete(f"/api/v1/api-tokens/{token.json()['id']}")

    log = await _log(instance.client, subject_type="api_token")

    assert _subjects(log["items"]) == [
        ("api_token.revoked", "ada", "ci"),
        ("api_token.created", "bob", "ci"),
    ]
    assert log["items"][1]["details"] == {"scope": "read", "expires_at": "2026-04-01T12:00:00Z"}
    assert token.json()["token"] not in str(log)
