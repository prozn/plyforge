"""What webhooks deliver: each event rendered from the API's models, and the envelopes
published in the OpenAPI `webhooks` section."""

from typing import TYPE_CHECKING

from fastapi import APIRouter

from plyforge.api.schemas import (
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
from plyforge.api.tests import test_view
from plyforge.api.worker_views import worker_row
from plyforge.models import BlockReason, TestType, WebhookEventType
from plyforge.webhooks import Message, Rendered
from plyforge.workers import announce_offline

if TYPE_CHECKING:
    from pydantic import BaseModel
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.api.schemas import Test, WorkerRow
    from plyforge.models import Webhook, WebhookEvent
    from plyforge.services import Services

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


def _test_message(event: WebhookEvent, test: Test, url: str) -> Message:
    by = str(event.details.get("by", ""))
    name = _test_name(test)
    result = result_line(test)
    match event.type:
        case WebhookEventType.TEST_CREATED:
            title = f"{name} created"
            result = f"{_TYPE_NAMES[test.type]} · {test.tc} · by {test.author}"
        case WebhookEventType.TEST_STARTED:
            title = f"{name} started"
        case WebhookEventType.TEST_FINISHED:
            title = f"{name} finished"
        case WebhookEventType.TEST_STOPPED:
            how = "cancelled" if event.details.get("action") == "cancel" else "finished"
            title = f"{name} {how} by {by}"
        case WebhookEventType.TEST_PAUSED:
            title = f"{name} paused by {by}"
        case WebhookEventType.TEST_RESUMED:
            title = f"{name} resumed by {by}"
        case _:
            reason = _BLOCK_REASONS.get(BlockReason(str(event.details["reason"])), "")
            title = f"{name}: {event.details['worker']} Blocked ({reason})"
            if test.build_failing:
                result = f"Build failing · {result}"
    return Message(title=title, line=result, url=url)


def _test_data(event: WebhookEvent, test: Test, url: str) -> BaseModel:
    details = event.details
    match event.type:
        case WebhookEventType.TEST_FINISHED:
            return TestFinishedData(test=test, url=url, result=result_line(test))
        case WebhookEventType.TEST_STOPPED:
            action = "cancel" if details.get("action") == "cancel" else "finish"
            return TestStoppedData(test=test, url=url, by=str(details["by"]), action=action)
        case WebhookEventType.TEST_PAUSED | WebhookEventType.TEST_RESUMED:
            return TestControlData(test=test, url=url, by=str(details["by"]))
        case WebhookEventType.TEST_PROBLEM:
            return TestProblemData(
                test=test,
                url=url,
                problem="worker_blocked",
                worker=str(details["worker"]),
                reason=BlockReason(str(details["reason"])),
            )
        case _:
            return TestEventData(test=test, url=url)


def _worker_rendered(event: WebhookEvent, worker: WorkerRow, url: str) -> Rendered:
    details = event.details
    by = str(details.get("by", ""))
    data: BaseModel
    match event.type:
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
    return Rendered(data.model_dump(mode="json"), message)


async def render(db: AsyncSession, services: Services, event: WebhookEvent) -> Rendered | None:
    """The event's payload from what it is about as it stands now; None if that is gone."""
    base = services.settings.public_url
    if event.test_id is not None:
        test = await test_view(db, services, event.test_id)
        if test is None:
            return None
        url = f"{base}/tests/{test.id}"
        data = _test_data(event, test, url)
        return Rendered(data.model_dump(mode="json"), _test_message(event, test, url))
    if event.worker_id is not None:
        worker = await worker_row(db, event.worker_id, services.clock.now())
        if worker is None:
            return None
        return _worker_rendered(event, worker, f"{base}/workers/{worker.id}")
    return None


async def deliver(services: Services) -> None:
    """One pass of the background task: announce workers that went offline, attempt
    every delivery that is due, and prune the delivery log."""

    async def rendered(db: AsyncSession, event: WebhookEvent) -> Rendered | None:
        return await render(db, services, event)

    async with services.database.session() as db:
        await announce_offline(db, services)
    await services.webhooks.deliver_due(services.database, rendered)
    async with services.database.session() as db:
        await services.webhooks.prune(db)


def test_event(services: Services, webhook: Webhook) -> Rendered:
    """What Send test event delivers to a webhook."""
    url = f"{services.settings.public_url}/settings/webhooks/{webhook.id}"
    data = WebhookTestData(webhook=webhook.name, url=url)
    message = Message(
        f"Test event for webhook {webhook.name}", "Plyforge can reach this webhook.", url
    )
    return Rendered(data.model_dump(mode="json"), message)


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
