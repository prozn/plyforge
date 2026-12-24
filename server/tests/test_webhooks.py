"""Webhooks: admins send the instance's events to their tools, delivered from an outbox
with retries, through a local receiver standing in for the network."""

import json
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2
import pytest
from webhook_receiver import verify

from conftest import Instance, StartInstance, drawn_pairs, raw_worker, setup_test

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo


async def create_webhook(instance: Instance, **body: object) -> dict:
    """A webhook the signed-in admin creates, sent to a receiver URL unless `url` says."""
    response = await instance.client.post(
        "/api/v1/webhooks", json={"name": "chat", "url": "https://hooks.example/in", **body}
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()


async def test_a_new_test_is_sent_signed_with_its_snapshot(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    hook = await create_webhook(instance)

    test = await instance.create_test("stub", dev_ref="patch", base_ref="main")

    await instance.deliver_webhooks()
    received = instance.webhooks.requests[0]
    assert received.url == "https://hooks.example/in"
    assert verify(hook["secret"], received)
    envelope = received.json()
    assert envelope["id"] == received.headers["webhook-id"]
    assert envelope["type"] == "test.created"
    assert envelope["instance_url"] == "http://plyforge.test"
    assert datetime.fromisoformat(envelope["timestamp"]) == datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert envelope["data"]["url"] == f"http://plyforge.test/tests/{test['id']}"
    assert envelope["data"]["test"] == {**test, "actions": []}


async def deliveries(instance: Instance, hook_id: int) -> list[dict]:
    response = await instance.client.get(f"/api/v1/webhooks/{hook_id}/deliveries")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()["items"]


async def delivered(instance: Instance, hook_id: int) -> list[dict]:
    """The webhook's delivery log, newest first, after a pass of the background task."""
    await instance.deliver_webhooks()
    return await deliveries(instance, hook_id)


async def test_filters_choose_which_webhooks_hear_of_a_test(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """The Engine and test-type filters each leave out a test that doesn't match, and a
    webhook not subscribed to the event type never hears of it."""
    await instance.register_stub_engine(stub_engine)
    stub_engine.commit(bench=1, message="Other", branch="other")
    await instance.register_engine(stub_engine.url, name="Other")
    spsa_only = await create_webhook(instance, name="spsa", test_types=["spsa"])
    other_only = await create_webhook(instance, name="other", engines=["other"])
    workers_only = await create_webhook(instance, name="workers", event_types=["worker.offline"])
    matching = await create_webhook(
        instance, name="stub", engines=["stub"], test_types=["fixed_games"]
    )

    await instance.create_test("stub", dev_ref="patch", base_ref="main")

    await instance.deliver_webhooks()
    received = instance.webhooks.requests[0]
    assert received.json()["type"] == "test.created"
    assert [
        len(await deliveries(instance, h["id"]))
        for h in (spsa_only, other_only, workers_only, matching)
    ] == [0, 0, 0, 1]
    assert matching["event_types"] == [
        "test.created",
        "test.started",
        "test.finished",
        "test.stopped",
        "test.paused",
        "test.resumed",
        "test.problem",
        "datagen_run.created",
        "datagen_run.started",
        "datagen_run.finished",
        "datagen_run.stopped",
        "datagen_run.paused",
        "datagen_run.resumed",
        "datagen_run.problem",
    ]


@pytest.mark.parametrize(
    ("chat", "expected"),
    [
        (
            "discord",
            {
                "embeds": [
                    {
                        "title": "Test {id} (stub): patch vs main created",
                        "description": "Fixed-games · 10+0.1 · by ada",
                        "url": "http://plyforge.test/tests/{id}",
                    }
                ]
            },
        ),
        (
            "slack",
            {
                "text": "<http://plyforge.test/tests/{id}|"
                "Test {id} (stub): patch vs main created>\nFixed-games · 10+0.1 · by ada"
            },
        ),
    ],
)
async def test_chat_formats_send_a_title_result_line_and_link_unsigned(
    instance: Instance, stub_engine: StubEngineRepo, chat: str, expected: dict
) -> None:
    await instance.register_stub_engine(stub_engine)
    await create_webhook(instance, format=chat)

    test = await instance.create_test("stub", dev_ref="patch", base_ref="main")

    await instance.deliver_webhooks()
    received = instance.webhooks.requests[0]
    assert received.json() == json.loads(json.dumps(expected).replace("{id}", str(test["id"])))
    assert "webhook-signature" not in received.headers


async def test_a_test_s_life_is_sent_as_it_happens(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Started at its first pair, finished by itself with its result, and paused,
    resumed and stopped by someone, who is named."""
    test_id, token = await setup_test(instance, stub_engine, games=4)
    await create_webhook(
        instance, event_types=["test.started", "test.finished", "test.paused", "test.resumed"]
    )
    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await worker.report(batch["id"], **drawn_pairs("0", 1))
        await instance.deliver_webhooks()
        await instance.client.post(f"/api/v1/tests/{test_id}/pause")
        await instance.deliver_webhooks()
        await instance.client.post(f"/api/v1/tests/{test_id}/resume")
        await instance.deliver_webhooks()
        await worker.report(batch["id"], **drawn_pairs("0-1", 2))
        await instance.deliver_webhooks()
    sent = [r.json() for r in instance.webhooks.requests]
    assert [e["type"] for e in sent] == [
        "test.started",
        "test.paused",
        "test.resumed",
        "test.finished",
    ]
    assert sent[1]["data"]["by"] == "ada"
    assert sent[3]["data"]["test"]["state"] == "finished"
    assert sent[3]["data"]["result"] == "Elo +0.0 ± 17.0 · 4 games"


async def test_an_event_is_sent_as_things_stood_when_it_happened(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Rendered with its change, not at its first attempt: a pause is sent as paused
    though the test was resumed before the background task ran, and a test deleted
    meanwhile is still announced."""
    test_id = await instance.create_stub_test(stub_engine, games=12)
    await create_webhook(instance, event_types=["test.paused", "test.resumed"])

    await instance.client.post(f"/api/v1/tests/{test_id}/pause")
    await instance.client.post(f"/api/v1/tests/{test_id}/resume")
    await instance.client.delete(f"/api/v1/tests/{test_id}")
    await instance.deliver_webhooks()

    sent = [r.json() for r in instance.webhooks.requests]
    assert [(e["type"], e["data"]["test"]["state"]) for e in sent] == [
        ("test.paused", "paused"),
        ("test.resumed", "pending"),
    ]


async def test_someone_stopping_a_test_is_sent_with_who_and_how(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=12)
    await create_webhook(instance, event_types=["test.stopped"])

    await instance.client.post(f"/api/v1/tests/{test_id}/cancel")

    await instance.deliver_webhooks()
    received = instance.webhooks.requests[0]
    data = received.json()["data"]
    assert (data["by"], data["action"], data["test"]["state"]) == ("ada", "cancel", "cancelled")


async def test_a_blocked_worker_is_sent_as_a_test_problem(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)
    await create_webhook(instance, format="slack", event_types=["test.problem"])
    async with raw_worker(instance, token, threads=1) as worker:
        short_id = worker.client.headers["X-Plyforge-Worker-Id"][:8]
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        await worker.client.post(
            f"/worker/batch/{batch['id']}/failure",
            json={"failed": "dev", "error": "make exited with 2", "log": "error"},
        )

    await instance.deliver_webhooks()
    received = instance.webhooks.requests[0]
    assert received.json() == {
        "text": f"<http://plyforge.test/tests/{test_id}|Test {test_id} (stub): patch vs main: "
        f"ada · {short_id} Blocked (build failed)>\nBuild failing · No games yet"
    }


async def test_workers_disabled_enabled_and_gone_offline_are_sent(
    instance: Instance,
) -> None:
    """While Public view is off, worker events still redact worker identity.

    Offline is sent after the inactive threshold, once per period of inactivity.
    """
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]
    hook = await create_webhook(
        instance, event_types=["worker.disabled", "worker.enabled", "worker.offline"]
    )
    async with raw_worker(instance, token, threads=1) as worker:
        worker_id = worker.client.headers["X-Plyforge-Worker-Id"]
        await instance.client.post(
            f"/api/v1/workers/{worker_id}/disable", json={"reason": "noisy fans"}
        )
        await instance.deliver_webhooks()
        await instance.client.post(f"/api/v1/workers/{worker_id}/enable")
        await instance.deliver_webhooks()
        instance.clock.advance(timedelta(minutes=6))
        await instance.deliver_webhooks()
        instance.clock.advance(timedelta(minutes=1))
        await instance.deliver_webhooks()  # a pass that finds nothing new
        await worker.restart()
        instance.clock.advance(timedelta(minutes=6))
        await instance.deliver_webhooks()
    settings = await instance.client.get("/api/v1/instance/settings")
    assert settings.json()["public_view"] is False
    offline, again = instance.webhooks.requests[2:]

    sent = [r.json() for r in instance.webhooks.requests]
    assert [e["type"] for e in sent] == [
        "worker.disabled",
        "worker.enabled",
        "worker.offline",
        "worker.offline",
    ]
    assert (sent[0]["data"]["by"], sent[0]["data"]["reason"]) == ("ada", "noisy fans")
    assert offline.json()["data"]["worker"]["state"] == "offline"
    assert all(
        e["data"]["worker"]["name"] == f"ada · {worker_id[:8]}"
        and e["data"]["worker"]["token_label"] is None
        for e in sent
    )
    assert offline.json()["data"]["url"] == f"http://plyforge.test/workers/{worker_id}"
    assert again.json()["id"] != offline.json()["id"]
    assert [d["type"] for d in await deliveries(instance, hook["id"])] == [
        "worker.offline",
        "worker.offline",
        "worker.enabled",
        "worker.disabled",
    ]


async def test_a_failed_delivery_is_retried_after_a_backoff_with_the_same_id(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    hook = await create_webhook(instance)
    instance.webhooks.failing(1)

    sent = await instance.client.post(f"/api/v1/webhooks/{hook['id']}/test")
    [failed] = await delivered(instance, hook["id"])
    instance.clock.advance(timedelta(seconds=119))
    [waiting] = await delivered(instance, hook["id"])
    instance.clock.advance(timedelta(seconds=1))
    [succeeded] = await delivered(instance, hook["id"])

    first, second = instance.webhooks.requests
    assert sent.status_code == HTTPStatus.CREATED, sent.text
    assert (failed["state"], failed["status_code"], failed["snippet"]) == (
        "pending",
        500,
        "receiver broke",
    )
    assert failed["next_attempt_at"] == "2026-01-01T12:02:00Z"
    assert waiting["attempts"] == failed["attempts"]  # not due yet
    assert (succeeded["state"], succeeded["status_code"]) == ("succeeded", 204)
    assert first.headers["webhook-id"] == second.headers["webhook-id"]
    assert verify(hook["secret"], second)


@pytest.mark.parametrize(
    ("retry_after", "next_attempt_at"),
    [
        ("600", "2026-01-01T12:10:00Z"),
        # None at all is a wait too, not a reason to back off as usual.
        ("0", "2026-01-01T12:00:00Z"),
        # Past what a timedelta holds: capped at an hour, not an error.
        ("1e20", "2026-01-01T13:00:00Z"),
    ],
)
async def test_retry_after_puts_off_the_next_attempt(
    instance: Instance, retry_after: str, next_attempt_at: str
) -> None:
    await instance.create_first_admin()
    hook = await create_webhook(instance)
    instance.webhooks.answer(
        httpx2.Response(HTTPStatus.TOO_MANY_REQUESTS, headers={"Retry-After": retry_after})
    )

    await instance.client.post(f"/api/v1/webhooks/{hook['id']}/test")
    [throttled] = await delivered(instance, hook["id"])

    assert throttled["status_code"] == HTTPStatus.TOO_MANY_REQUESTS
    assert throttled["next_attempt_at"] == next_attempt_at


async def test_an_attempt_times_out_however_its_answer_trickles_in(
    start_instance: StartInstance,
) -> None:
    """The timeout is for the whole attempt: a receiver sending a byte at a time never
    lets a single read time out."""
    async with start_instance(webhook_timeout_seconds=0.05) as instance:
        await instance.create_first_admin()
        hook = await create_webhook(instance)
        instance.webhooks.trickle = True

        await instance.client.post(f"/api/v1/webhooks/{hook['id']}/test")
        [timed_out] = await delivered(instance, hook["id"])

    assert (timed_out["state"], timed_out["status_code"]) == ("pending", None)
    assert timed_out["snippet"] == "Timed out after 0.05 s."


async def test_a_delivery_gives_up_after_six_attempts_over_about_an_hour(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    hook = await create_webhook(instance)
    instance.webhooks.down = True

    await instance.client.post(f"/api/v1/webhooks/{hook['id']}/test")
    for wait in (2, 4, 8, 16, 32):
        await instance.deliver_webhooks()
        instance.clock.advance(timedelta(minutes=wait))
    [failed] = await delivered(instance, hook["id"])

    assert (failed["state"], len(failed["attempts"])) == ("failed", 6)
    assert failed["next_attempt_at"] is None
    assert failed["status_code"] is None
    assert failed["snippet"].startswith("Couldn't send")


async def test_a_webhook_failing_for_a_day_is_auto_disabled_until_turned_on(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    hook = await create_webhook(instance)
    member = await instance.join("bob")
    instance.webhooks.down = True
    await instance.client.post(f"/api/v1/webhooks/{hook['id']}/test")
    await instance.deliver_webhooks()

    instance.clock.advance(timedelta(hours=24))
    await instance.deliver_webhooks()
    after = (await instance.client.get(f"/api/v1/webhooks/{hook['id']}")).json()
    totals = (await instance.client.get("/api/v1/instance/totals")).json()
    member_totals = (await member.get("/api/v1/instance/totals")).json()
    log = (await instance.client.get("/api/v1/audit", params={"subject_type": "webhook"})).json()
    instance.webhooks.down = False
    await instance.client.post(f"/api/v1/webhooks/{hook['id']}/test")
    [tested, _] = await delivered(instance, hook["id"])
    turned_on = await instance.client.patch(
        f"/api/v1/webhooks/{hook['id']}", json={"enabled": True}
    )

    assert (after["enabled"], after["auto_disabled_at"]) == (False, "2026-01-02T12:00:00Z")
    assert totals["webhooks_auto_disabled"] == 1
    assert member_totals["webhooks_auto_disabled"] is None
    assert log["items"][0]["action"] == "webhook.auto_disabled"
    assert log["items"][0]["actor"] is None
    assert tested["state"] == "succeeded"  # a test event goes even to a webhook turned off
    assert (turned_on.json()["enabled"], turned_on.json()["auto_disabled_at"]) == (True, None)


async def test_pending_deliveries_survive_a_restart(
    start_instance: StartInstance, stub_engine: StubEngineRepo
) -> None:
    """A delivery queued but never attempted, and one waiting for its retry, are both
    sent by the restarted instance."""
    async with start_instance() as instance:
        await instance.register_stub_engine(stub_engine)
        cookie = instance.client.cookies["plyforge_session"]
        hook = await create_webhook(instance)
        instance.webhooks.failing(1)
        await instance.create_test("stub", dev_ref="patch", base_ref="main")
        await instance.deliver_webhooks()
        await instance.create_test("stub", dev_ref="patch", base_ref="main")

    async with start_instance() as instance:
        instance.client.cookies["plyforge_session"] = cookie
        instance.clock.advance(timedelta(minutes=2))
        log = await delivered(instance, hook["id"])

    first, *retried = instance.webhooks.requests
    assert [(d["state"], len(d["attempts"])) for d in log] == [("succeeded", 1), ("succeeded", 2)]
    assert first.headers["webhook-id"] in [r.headers["webhook-id"] for r in retried]


async def test_redeliver_sends_the_same_message_again(instance: Instance) -> None:
    await instance.create_first_admin()
    hook = await create_webhook(instance)
    await instance.client.post(f"/api/v1/webhooks/{hook['id']}/test")
    [first_delivery] = await delivered(instance, hook["id"])

    again = await instance.client.post(
        f"/api/v1/webhooks/{hook['id']}/deliveries/{first_delivery['id']}/redeliver"
    )
    log = await delivered(instance, hook["id"])

    first, second = instance.webhooks.requests
    assert again.status_code == HTTPStatus.CREATED, again.text
    assert first.json()["type"] == "webhook.test"
    assert first.json()["data"]["webhook"] == "chat"
    assert second.body == first.body
    assert [(d["event_id"], d["state"]) for d in log] == [
        (first_delivery["event_id"], "succeeded")
    ] * 2


async def test_a_regenerated_secret_signs_from_then_on(instance: Instance) -> None:
    await instance.create_first_admin()
    hook = await create_webhook(instance)

    regenerated = await instance.client.post(f"/api/v1/webhooks/{hook['id']}/secret")
    await instance.client.post(f"/api/v1/webhooks/{hook['id']}/test")
    await instance.deliver_webhooks()
    received = instance.webhooks.requests[0]

    secret = regenerated.json()["secret"]
    assert secret != hook["secret"]
    assert verify(secret, received)
    assert not verify(hook["secret"], received)


async def test_the_delivery_log_keeps_14_days(instance: Instance) -> None:
    await instance.create_first_admin()
    hook = await create_webhook(instance)
    await instance.client.post(f"/api/v1/webhooks/{hook['id']}/test")
    kept = await delivered(instance, hook["id"])

    instance.clock.advance(timedelta(days=14, minutes=1))

    assert len(kept) == 1
    assert await delivered(instance, hook["id"]) == []


async def test_only_admins_manage_webhooks_and_each_change_is_audited(
    instance: Instance,
) -> None:
    """Approvers read the audit log, so it says only that a webhook's URL changed: a
    Discord or Slack URL is itself a secret."""
    await instance.create_first_admin()
    approver = await instance.join("bea", role="approver")
    hook = await create_webhook(instance)

    refused = await approver.get("/api/v1/webhooks")
    edited = await instance.client.patch(
        f"/api/v1/webhooks/{hook['id']}",
        json={"name": "alerts", "format": "discord", "url": "https://discord.example/api/x"},
    )
    tested = await instance.client.post(f"/api/v1/webhooks/{hook['id']}/test")
    redelivered = await instance.client.post(
        f"/api/v1/webhooks/{hook['id']}/deliveries/{tested.json()['id']}/redeliver"
    )
    deleted = await instance.client.delete(f"/api/v1/webhooks/{hook['id']}")
    log = await approver.get("/api/v1/audit", params={"subject_type": "webhook"})

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert "secret" not in edited.json()
    assert redelivered.status_code == HTTPStatus.CREATED, redelivered.text
    assert deleted.status_code == HTTPStatus.NO_CONTENT
    assert [(e["action"], e["details"]) for e in reversed(log.json()["items"])] == [
        ("webhook.created", {"format": "json"}),
        (
            "webhook.edited",
            {
                "name": {"from": "chat", "to": "alerts"},
                "format": {"from": "json", "to": "discord"},
                "url": "set",
            },
        ),
        ("webhook.test_sent", {}),
        (
            "webhook.redelivered",
            {"event_id": tested.json()["event_id"], "type": "webhook.test"},
        ),
        ("webhook.deleted", {}),
    ]
    assert "example" not in log.text


async def test_a_webhook_names_real_engines_and_subscribable_events(
    instance: Instance,
) -> None:
    await instance.create_first_admin()

    unknown = await instance.client.post(
        "/api/v1/webhooks",
        json={"name": "x", "url": "https://hooks.example/in", "engines": ["nope"]},
    )
    test_only = await instance.client.post(
        "/api/v1/webhooks",
        json={"name": "x", "url": "https://hooks.example/in", "event_types": ["webhook.test"]},
    )

    assert unknown.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert unknown.json()["errors"][0]["loc"] == ["body", "engines", 0]
    assert test_only.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


async def test_event_schemas_are_published_in_the_openapi_webhooks_section(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    schema = (await instance.client.get("/api/v1/openapi.json")).json()

    assert set(schema["webhooks"]) == {
        "test.created",
        "test.started",
        "test.finished",
        "test.stopped",
        "test.paused",
        "test.resumed",
        "test.problem",
        "datagen_run.created",
        "datagen_run.started",
        "datagen_run.finished",
        "datagen_run.stopped",
        "datagen_run.paused",
        "datagen_run.resumed",
        "datagen_run.problem",
        "worker.disabled",
        "worker.enabled",
        "worker.offline",
        "webhook.test",
    }
    body = schema["webhooks"]["test.finished"]["post"]["requestBody"]
    assert body["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/TestFinishedEnvelope"
    }


async def test_missing_webhooks_and_deliveries_are_not_found(instance: Instance) -> None:
    await instance.create_first_admin()
    hook = await create_webhook(instance)

    webhook = await instance.client.get("/api/v1/webhooks/999999")
    delivery = await instance.client.post(
        f"/api/v1/webhooks/{hook['id']}/deliveries/999999/redeliver"
    )

    assert (webhook.status_code, webhook.json()["type"]) == (
        HTTPStatus.NOT_FOUND,
        "webhook-not-found",
    )
    assert (delivery.status_code, delivery.json()["type"]) == (
        HTTPStatus.NOT_FOUND,
        "webhook-delivery-not-found",
    )


async def test_api_tokens_may_not_see_or_change_webhooks(instance: Instance) -> None:
    """Even an admin's write token: a chat URL is itself a secret."""
    await instance.create_first_admin()
    hook = await create_webhook(instance)
    token = await instance.client.post("/api/v1/api-tokens", json={"label": "ci", "scope": "write"})
    script = await instance.stack.enter_async_context(
        httpx2.AsyncClient(
            transport=instance.transport,
            base_url=instance.url,
            headers={"Authorization": f"Bearer {token.json()['token']}"},
        )
    )

    listed = await script.get("/api/v1/webhooks")
    created = await script.post(
        "/api/v1/webhooks", json={"name": "x", "url": "https://hooks.example/in"}
    )
    secret = await script.post(f"/api/v1/webhooks/{hook['id']}/secret")

    assert [(r.status_code, r.json()["type"]) for r in (listed, created, secret)] == [
        (HTTPStatus.FORBIDDEN, "session-required")
    ] * 3
