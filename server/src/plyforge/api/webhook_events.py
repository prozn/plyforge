"""What webhooks deliver: each event rendered from the API's models into the envelopes
published in the OpenAPI `webhooks` section, and its chat message."""

from typing import TYPE_CHECKING

from fastapi import APIRouter

from plyforge.api.schemas import (
    Envelope,
    TestControlData,
    TestCreatedEnvelope,
    TestEventData,
    TestFinishedData,
    TestFinishedEnvelope,
    TestPausedEnvelope,
    TestProblemData,
    TestProblemEnvelope,
    TestResumedEnvelope,
    TestStartedEnvelope,
    TestStoppedData,
    TestStoppedEnvelope,
    WebhookTestData,
    WebhookTestEnvelope,
    WorkerDisabledData,
    WorkerDisabledEnvelope,
    WorkerEnabledData,
    WorkerEnabledEnvelope,
    WorkerEventData,
    WorkerOfflineEnvelope,
)
from plyforge.api.tests import find_test_view
from plyforge.api.worker_views import public_worker_row
from plyforge.models import BlockReason, TestType, WebhookEventType
from plyforge.webhooks import Message, Rendered
from plyforge.workers import announce_offline

if TYPE_CHECKING:
    from pydantic import BaseModel, JsonValue
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.api.schemas import Test, WorkerRow
    from plyforge.clock import Clock
    from plyforge.models import Webhook
    from plyforge.services import Services
    from plyforge.webhooks import Occurrence, Render

_TYPE_NAMES = {TestType.SPRT: "SPRT", TestType.FIXED_GAMES: "Fixed-games", TestType.SPSA: "SPSA"}
_BLOCK_REASONS = {
    BlockReason.BENCH_MISMATCH: "wrong bench",
    BlockReason.BENCH_FAILED: "bench failed",
    BlockReason.TOO_SLOW: "too slow",
    BlockReason.BUILD_FAILED: "build failed",
    BlockReason.TIME_LOSSES: "time losses",
    BlockReason.FILE_FAILED: "file failed",
}
# How many tuned parameters an SPSA result line names.
_SPSA_PARAMETERS = 4
# The published envelope of each event type, which every Generic JSON delivery is.
_ENVELOPES: dict[WebhookEventType, type[Envelope]] = {
    WebhookEventType.TEST_CREATED: TestCreatedEnvelope,
    WebhookEventType.TEST_STARTED: TestStartedEnvelope,
    WebhookEventType.TEST_FINISHED: TestFinishedEnvelope,
    WebhookEventType.TEST_STOPPED: TestStoppedEnvelope,
    WebhookEventType.TEST_PAUSED: TestPausedEnvelope,
    WebhookEventType.TEST_RESUMED: TestResumedEnvelope,
    WebhookEventType.TEST_PROBLEM: TestProblemEnvelope,
    WebhookEventType.WORKER_DISABLED: WorkerDisabledEnvelope,
    WebhookEventType.WORKER_ENABLED: WorkerEnabledEnvelope,
    WebhookEventType.WORKER_OFFLINE: WorkerOfflineEnvelope,
    WebhookEventType.WEBHOOK_TEST: WebhookTestEnvelope,
}


def _signed(value: float, digits: int = 1) -> str:
    """A number with its sign, never a negative zero."""
    return f"{round(value, digits) or 0.0:+.{digits}f}"


def _number(value: float, digits: int = 2) -> str:
    return f"{round(value, digits) or 0.0:.{digits}f}"


def result_line(test: Test) -> str:
    """A test's results as people read them: `LLR 2.96 (-2.94, 2.94) · Elo +3.1 ± 2.0`
    for an SPRT, the Elo for Fixed-games and the values so far for SPSA."""
    progress = test.spsa_progress
    if progress is not None:
        values = ", ".join(
            f"{p.name} {_number(p.value)}" for p in progress.parameters[:_SPSA_PARAMETERS]
        )
        more = len(progress.parameters) - _SPSA_PARAMETERS
        return f"{progress.iterations} iterations · {values}" + (
            f" +{more} more" if more > 0 else ""
        )
    stats = test.stats
    if stats is None:
        return "No games yet"
    if stats.sprt is not None and test.sprt is not None:
        verdict = "" if test.verdict is None else f"{test.verdict.value.title()} · "
        bounds = f"({_number(test.sprt.lower)}, {_number(test.sprt.upper)})"
        error = (stats.sprt.elo_high - stats.sprt.elo_low) / 2
        return (
            f"{verdict}LLR {_number(stats.sprt.llr)} {bounds} · "
            f"Elo {_signed(stats.sprt.elo)} ± {error:.1f}"
        )
    return f"Elo {_signed(stats.elo.value)} ± {stats.elo.error:.1f} · {test.results.games} games"


def _test_name(test: Test) -> str:
    label = test.title or f"{test.dev.ref} vs {test.base.ref}"
    return f"Test {test.id} ({test.engine}): {label}"


def _test_rendered(
    occurrence: Occurrence, test: Test, url: str, worker_label: str | None
) -> tuple[BaseModel, Message]:
    """A test's event: its envelope's data, and its chat message."""
    details = occurrence.details
    by = str(details.get("by", ""))
    name = _test_name(test)
    result = result_line(test)
    data: BaseModel
    match occurrence.type:
        case WebhookEventType.TEST_CREATED:
            data = TestEventData(test=test, url=url)
            title = f"{name} created"
            result = f"{_TYPE_NAMES[test.type]} · {test.tc} · by {test.author}"
        case WebhookEventType.TEST_STARTED:
            data = TestEventData(test=test, url=url)
            title = f"{name} started"
        case WebhookEventType.TEST_FINISHED:
            data = TestFinishedData(test=test, url=url, result=result)
            title = f"{name} finished"
        case WebhookEventType.TEST_STOPPED:
            cancelled = details.get("action") == "cancel"
            action = "cancel" if cancelled else "finish"
            data = TestStoppedData(test=test, url=url, by=by, action=action)
            title = f"{name} {'cancelled' if cancelled else 'finished'} by {by}"
        case WebhookEventType.TEST_PAUSED:
            data = TestControlData(test=test, url=url, by=by)
            title = f"{name} paused by {by}"
        case WebhookEventType.TEST_RESUMED:
            data = TestControlData(test=test, url=url, by=by)
            title = f"{name} resumed by {by}"
        case _:
            reason = BlockReason(str(details["reason"]))
            worker = worker_label or "Worker"
            data = TestProblemData(
                test=test, url=url, problem="worker_blocked", worker=worker, reason=reason
            )
            title = f"{name}: {worker} Blocked ({_BLOCK_REASONS.get(reason, '')})"
            if test.build_failing:
                result = f"Build failing · {result}"
    return data, Message(title=title, line=result, url=url)


def _worker_rendered(
    occurrence: Occurrence, worker: WorkerRow, url: str
) -> tuple[BaseModel, Message]:
    """A worker's event: its envelope's data, and its chat message."""
    details = occurrence.details
    by = str(details.get("by", ""))
    data: BaseModel
    match occurrence.type:
        case WebhookEventType.WORKER_DISABLED:
            reason = str(details.get("reason", ""))
            data = WorkerDisabledData(worker=worker, url=url, by=by, reason=reason)
            message = Message(f"Worker {worker.name} disabled by {by}", reason, url)
        case WebhookEventType.WORKER_ENABLED:
            data = WorkerEnabledData(worker=worker, url=url, by=by)
            message = Message(
                f"Worker {worker.name} re-enabled by {by}", f"Owner: {worker.owner}", url
            )
        case _:
            data = WorkerEventData(worker=worker, url=url)
            seen = worker.last_seen_at.strftime("%Y-%m-%d %H:%M UTC")
            message = Message(f"Worker {worker.name} went offline", f"Last seen {seen}", url)
    return data, message


def _envelope(occurrence: Occurrence, instance_url: str, data: BaseModel) -> dict[str, JsonValue]:
    """The occurrence's payload, its envelope validated as the published model of its
    type, so what is sent is what the schema says."""
    envelope = _ENVELOPES[occurrence.type].model_validate(
        {
            "id": occurrence.id,
            "type": occurrence.type.value,
            "timestamp": occurrence.at,
            "instance_url": instance_url,
            "data": data,
        }
    )
    return envelope.model_dump(mode="json")


def renderer(clock: Clock, public_url: str) -> Render:
    """Renders each event from what it is about as it stands in the change's
    transaction; None if that is gone."""

    async def render(db: AsyncSession, occurrence: Occurrence) -> Rendered | None:
        now = clock.now()
        if occurrence.test_id is not None:
            test = await find_test_view(db, occurrence.test_id, now, public=True)
            if test is None:
                return None
            url = f"{public_url}/tests/{test.id}"
            worker = (
                None
                if occurrence.worker_id is None
                else await public_worker_row(db, occurrence.worker_id, now)
            )
            label = None if worker is None else worker.name
            data, message = _test_rendered(occurrence, test, url, label)
        elif occurrence.worker_id is not None:
            worker = await public_worker_row(db, occurrence.worker_id, now)
            if worker is None:
                return None
            url = f"{public_url}/workers/{worker.id}"
            data, message = _worker_rendered(occurrence, worker, url)
        else:
            return None
        return Rendered(_envelope(occurrence, public_url, data), message)

    return render


async def deliver(services: Services) -> None:
    """One pass of the background task: announce workers that went offline, attempt
    every delivery that is due, and prune the delivery log."""
    async with services.database.session() as db:
        await announce_offline(db, services)
    await services.webhooks.deliver_due(services.database)
    async with services.database.session() as db:
        await services.webhooks.prune(db)


def test_event(services: Services, webhook: Webhook, occurrence: Occurrence) -> Rendered:
    """What Send test event delivers to a webhook."""
    base = services.settings.public_url
    url = f"{base}/settings/webhooks/{webhook.id}"
    data = WebhookTestData(webhook=webhook.name, url=url)
    message = Message(
        f"Test event for webhook {webhook.name}", "Plyforge can reach this webhook.", url
    )
    return Rendered(_envelope(occurrence, base, data), message)


# The OpenAPI `webhooks` section: what a Generic JSON webhook receives for each event
# type, signed per Standard Webhooks. Discord and Slack webhooks get a chat message.
schemas = APIRouter(tags=["webhooks"])


@schemas.post("test.created")
def test_created_webhook(body: TestCreatedEnvelope) -> None:
    """A test was created."""


@schemas.post("test.started")
def test_started_webhook(body: TestStartedEnvelope) -> None:
    """A test's first pair was reported."""


@schemas.post("test.finished")
def test_finished_webhook(body: TestFinishedEnvelope) -> None:
    """A test ended by itself: by its verdict or at its last pair."""


@schemas.post("test.stopped")
def test_stopped_webhook(body: TestStoppedEnvelope) -> None:
    """Someone finished a test by hand or cancelled it."""


@schemas.post("test.paused")
def test_paused_webhook(body: TestPausedEnvelope) -> None:
    """Someone paused a test."""


@schemas.post("test.resumed")
def test_resumed_webhook(body: TestResumedEnvelope) -> None:
    """Someone resumed a test."""


@schemas.post("test.problem")
def test_problem_webhook(body: TestProblemEnvelope) -> None:
    """A worker was Blocked from a test."""


@schemas.post("worker.disabled")
def worker_disabled_webhook(body: WorkerDisabledEnvelope) -> None:
    """Someone disabled a worker."""


@schemas.post("worker.enabled")
def worker_enabled_webhook(body: WorkerEnabledEnvelope) -> None:
    """Someone re-enabled a worker."""


@schemas.post("worker.offline")
def worker_offline_webhook(body: WorkerOfflineEnvelope) -> None:
    """A worker went unseen past the instance's inactive threshold."""


@schemas.post("webhook.test")
def webhook_test_webhook(body: WebhookTestEnvelope) -> None:
    """An admin sent a test event to one webhook."""
