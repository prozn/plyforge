"""Outgoing webhooks: an outbox in Postgres, drained by a background task (ADR 0002).

A change that matters to webhooks calls `Webhooks.emit` in its own transaction, which
queues one delivery per matching webhook, so events are kept exactly when the change
is, and no request waits on a receiver. Once the transaction commits, the background
task wakes and delivers what is due. Each event's payload is rendered once, at its first
attempt, by a `Render` the API supplies, so every webhook and every retry send the same
snapshot.

Generic JSON deliveries are signed per Standard Webhooks
(https://www.standardwebhooks.com/); Discord and Slack ones are not, since their URL is
itself the secret.
"""

import base64
import hashlib
import hmac
import json
import logging
import secrets
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2
from sqlalchemy import delete, event, exists, select

from plyforge import audit
from plyforge.models import (
    AuditAction,
    DeliveryState,
    Test,
    Webhook,
    WebhookDelivery,
    WebhookEvent,
    WebhookEventType,
    WebhookFormat,
    Worker,
)

if TYPE_CHECKING:
    from pydantic import JsonValue
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Session

    from plyforge.clock import Clock
    from plyforge.db import Database

logger = logging.getLogger(__name__)

SECRET_PREFIX = "whsec_"  # noqa: S105  # the prefix Standard Webhooks gives secrets
SECRET_BYTES = 24
# How long one attempt may take, and how many attempts a delivery gets.
TIMEOUT_SECONDS = 10.0
ATTEMPTS = 6
# The wait after each failed attempt but the last: about an hour in all.
BACKOFF = (
    timedelta(minutes=1),
    timedelta(minutes=4),
    timedelta(minutes=10),
    timedelta(minutes=15),
    timedelta(minutes=30),
)
# The longest a receiver's `Retry-After` may put off the next attempt.
MAX_RETRY_AFTER = timedelta(hours=1)
# A webhook whose deliveries have only failed for this long is turned off.
FAILING_LIMIT = timedelta(hours=24)
# How long the delivery log keeps a delivery.
DELIVERY_LOG = timedelta(days=14)
# How much of a response body the delivery log keeps.
SNIPPET_LENGTH = 500
# How often the background task looks for due deliveries and offline workers when
# nothing wakes it sooner.
POLL_SECONDS = 15.0
# How many deliveries are attempted at once.
CONCURRENCY = 8
# How many due deliveries one pass picks up.
PASS_SIZE = 100


def new_secret() -> str:
    return SECRET_PREFIX + base64.b64encode(secrets.token_bytes(SECRET_BYTES)).decode()


def sign(secret: str, message_id: str, timestamp: int, body: bytes) -> str:
    """The `webhook-signature` header of a message, per Standard Webhooks: HMAC-SHA256 of
    `id.timestamp.body` under the secret's key."""
    key = base64.b64decode(secret.removeprefix(SECRET_PREFIX))
    signed = f"{message_id}.{timestamp}.".encode() + body
    digest = hmac.new(key, signed, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode()


@dataclass(frozen=True)
class Message:
    """A chat message's parts: a title, a result line and a link to the UI."""

    title: str
    line: str
    url: str


@dataclass(frozen=True)
class Rendered:
    """An event's payload: the envelope's `data`, and its chat message."""

    data: dict[str, JsonValue]
    message: Message


# Renders an event as it stands now, or None if what it is about is gone.
type Render = Callable[[AsyncSession, WebhookEvent], Awaitable[Rendered | None]]


def matches(webhook: Webhook, type_: WebhookEventType, test: Test | None) -> bool:
    """Whether an enabled webhook is told of an event: its types include it, and for a
    test's event, the test passes its Engine and test-type filters."""
    if not webhook.enabled or type_.value not in webhook.event_types:
        return False
    if test is None:
        return True
    engines = {test.dev_engine_id, test.base_engine_id}
    if webhook.engine_ids and not engines.intersection(webhook.engine_ids):
        return False
    return not webhook.test_types or test.type.value in webhook.test_types


@dataclass(frozen=True)
class _Outcome:
    ok: bool
    status_code: int | None
    snippet: str
    retry_after: timedelta | None = None


@dataclass(frozen=True)
class _Request:
    url: str
    body: bytes
    headers: dict[str, str]


class Webhooks:
    """Queues events for the webhooks they match, and delivers them."""

    def __init__(
        self, clock: Clock, instance_url: str, transport: httpx2.AsyncBaseTransport | None = None
    ) -> None:
        self._clock = clock
        self._instance_url = instance_url
        self._transport = transport
        # Made on first use, inside the event loop.
        self._wake: anyio.Event | None = None

    def wake(self) -> None:
        """Look for due deliveries now: new events were committed, or time moved on."""
        if self._wake is not None:
            self._wake.set()

    async def woken(self) -> None:
        """Wait until woken. Bound it with a cancel scope to look again after a while."""
        if self._wake is None:
            self._wake = anyio.Event()
        try:
            await self._wake.wait()
        finally:
            self._wake = anyio.Event()

    def _wake_after_commit(self, db: AsyncSession) -> None:
        def woken(_session: Session) -> None:
            self.wake()

        if not event.contains(db.sync_session, "after_commit", woken):
            event.listen(db.sync_session, "after_commit", woken, once=True)

    async def emit(
        self,
        db: AsyncSession,
        type_: WebhookEventType,
        *,
        test: Test | None = None,
        worker: Worker | None = None,
        details: dict[str, JsonValue] | None = None,
    ) -> None:
        """Queue an event for every webhook it matches, to be committed with the change
        it tells of. It is delivered once that commits."""
        webhooks = await db.scalars(select(Webhook).where(Webhook.enabled))
        matched = [w for w in webhooks if matches(w, type_, test)]
        if not matched:
            return
        queued = WebhookEvent(
            id=uuid.uuid4(),
            type=type_,
            at=self._clock.now(),
            test_id=None if test is None else test.id,
            worker_id=None if worker is None else worker.id,
            details=details or {},
        )
        self.queue(db, queued, matched)

    def queue(
        self,
        db: AsyncSession,
        queued: WebhookEvent,
        webhooks: list[Webhook],
        *,
        manual: bool = False,
    ) -> list[WebhookDelivery]:
        """Queue an event, rendered or not, for each of `webhooks`. A `manual` delivery,
        which an admin asked for, is sent even to a webhook that is turned off."""
        db.add(queued)
        deliveries = [self._delivery(webhook.id, queued, manual=manual) for webhook in webhooks]
        db.add_all(deliveries)
        self._wake_after_commit(db)
        return deliveries

    def redeliver(self, db: AsyncSession, delivery: WebhookDelivery) -> WebhookDelivery:
        """Queue a delivery's event again for its webhook, with fresh attempts, even if
        the webhook is turned off."""
        again = self._delivery(delivery.webhook_id, delivery.event, manual=True)
        db.add(again)
        self._wake_after_commit(db)
        return again

    def _delivery(
        self, webhook_id: int, queued: WebhookEvent, *, manual: bool = False
    ) -> WebhookDelivery:
        now = self._clock.now()
        return WebhookDelivery(
            webhook_id=webhook_id,
            event=queued,
            manual=manual,
            state=DeliveryState.PENDING,
            created_at=now,
            next_attempt_at=now,
            attempts=[],
        )

    async def prune(self, db: AsyncSession) -> None:
        """Drop deliveries older than the delivery log keeps, and the events left with
        none."""
        await db.execute(
            delete(WebhookDelivery).where(
                WebhookDelivery.created_at < self._clock.now() - DELIVERY_LOG
            )
        )
        await db.execute(
            delete(WebhookEvent).where(~exists().where(WebhookDelivery.event_id == WebhookEvent.id))
        )
        await db.commit()

    async def deliver_due(self, database: Database, render: Render) -> None:
        """Attempt every delivery that is due, a few at a time."""
        async with database.session() as db:
            due = await db.scalars(
                select(WebhookDelivery.id)
                .where(
                    WebhookDelivery.state == DeliveryState.PENDING,
                    WebhookDelivery.next_attempt_at <= self._clock.now(),
                )
                .order_by(WebhookDelivery.next_attempt_at, WebhookDelivery.id)
                .limit(PASS_SIZE)
            )
            ids = list(due.all())
        if not ids:
            return
        limiter = anyio.CapacityLimiter(CONCURRENCY)
        async with (
            httpx2.AsyncClient(transport=self._transport, timeout=TIMEOUT_SECONDS) as http,
            anyio.create_task_group() as tasks,
        ):
            for delivery_id in ids:
                tasks.start_soon(self._attempt, database, render, http, limiter, delivery_id)

    async def _attempt(
        self,
        database: Database,
        render: Render,
        http: httpx2.AsyncClient,
        limiter: anyio.CapacityLimiter,
        delivery_id: int,
    ) -> None:
        async with limiter:
            try:
                request = await self._prepare(database, render, delivery_id)
                if request is None:
                    return
                outcome = await self._send(http, request)
                await self._record(database, delivery_id, outcome)
            except Exception:
                logger.exception("Delivering webhook delivery %d failed", delivery_id)

    async def _prepare(
        self, database: Database, render: Render, delivery_id: int
    ) -> _Request | None:
        """The delivery's request, rendering its event first if this is its first
        attempt; None if it is no longer to be sent."""
        async with database.session() as db:
            delivery = await db.get(WebhookDelivery, delivery_id)
            if delivery is None or delivery.state != DeliveryState.PENDING:
                return None
            webhook = await db.get_one(Webhook, delivery.webhook_id)
            if not webhook.enabled and not delivery.manual:
                self._give_up(delivery, "Not sent: the webhook was turned off.")
                await db.commit()
                return None
            queued = delivery.event
            if queued.data is None or queued.message is None:
                rendered = await render(db, queued)
                if rendered is None:
                    self._give_up(delivery, "Not sent: what it was about was deleted.")
                    await db.commit()
                    return None
                queued.data, queued.message = rendered.data, asdict(rendered.message)
                await db.commit()
            return self._request(webhook, queued)

    def _request(self, webhook: Webhook, queued: WebhookEvent) -> _Request:
        headers = {"content-type": "application/json", "user-agent": "Plyforge-Webhooks"}
        if webhook.format == WebhookFormat.JSON:
            envelope = {
                "id": str(queued.id),
                "type": queued.type.value,
                "timestamp": queued.at.isoformat().replace("+00:00", "Z"),
                "instance_url": self._instance_url,
                "data": queued.data,
            }
            body = _json(envelope)
            timestamp = int(self._clock.now().timestamp())
            headers |= {
                "webhook-id": str(queued.id),
                "webhook-timestamp": str(timestamp),
                "webhook-signature": sign(webhook.secret, str(queued.id), timestamp, body),
            }
            return _Request(webhook.url, body, headers)
        message = Message(**_message_fields(queued.message))
        return _Request(webhook.url, _json(chat_message(webhook.format, message)), headers)

    async def _send(self, http: httpx2.AsyncClient, request: _Request) -> _Outcome:
        try:
            response = await http.post(request.url, content=request.body, headers=request.headers)
        except httpx2.TimeoutException:
            return _Outcome(
                ok=False, status_code=None, snippet=f"Timed out after {TIMEOUT_SECONDS:g} s."
            )
        except httpx2.HTTPError as error:
            return _Outcome(
                ok=False, status_code=None, snippet=f"Couldn't send: {error}"[:SNIPPET_LENGTH]
            )
        return _Outcome(
            ok=HTTPStatus.OK <= response.status_code < HTTPStatus.MULTIPLE_CHOICES,
            status_code=response.status_code,
            snippet=response.text[:SNIPPET_LENGTH],
            retry_after=_retry_after(response, self._clock.now()),
        )

    async def _record(self, database: Database, delivery_id: int, outcome: _Outcome) -> None:
        """Note the attempt, and what follows: success, a retry, or giving up; and turn
        off a webhook that has only failed for FAILING_LIMIT."""
        now = self._clock.now()
        async with database.session() as db:
            delivery = await db.get(WebhookDelivery, delivery_id)
            if delivery is None:  # its webhook was deleted meanwhile
                return
            webhook = await db.get_one(Webhook, delivery.webhook_id, with_for_update=True)
            _note_attempt(delivery, now, outcome.status_code, outcome.snippet)
            if outcome.ok:
                delivery.state, delivery.next_attempt_at = DeliveryState.SUCCEEDED, None
                webhook.failing_since = None
            else:
                tries = len(delivery.attempts)
                if tries >= ATTEMPTS:
                    delivery.state, delivery.next_attempt_at = DeliveryState.FAILED, None
                else:
                    wait = outcome.retry_after or BACKOFF[tries - 1]
                    delivery.next_attempt_at = now + wait
                self._failed(db, webhook, now)
            await db.commit()

    def _failed(self, db: AsyncSession, webhook: Webhook, now: datetime) -> None:
        if webhook.failing_since is None:
            webhook.failing_since = now
        elif webhook.enabled and now - webhook.failing_since >= FAILING_LIMIT:
            webhook.enabled = False
            webhook.auto_disabled_at = now
            audit.record(
                db,
                now,
                AuditAction.WEBHOOK_AUTO_DISABLED,
                audit.of_webhook(webhook),
                details={"failing_since": webhook.failing_since.isoformat()},
            )

    def _give_up(self, delivery: WebhookDelivery, why: str) -> None:
        delivery.state, delivery.next_attempt_at = DeliveryState.FAILED, None
        _note_attempt(delivery, self._clock.now(), None, why)


def _note_attempt(
    delivery: WebhookDelivery, at: datetime, status_code: int | None, snippet: str
) -> None:
    """Add an attempt to the delivery's log: its response code, None when no response
    came, and the start of the response or what went wrong."""
    attempt: dict[str, JsonValue] = {
        "at": at.isoformat(),
        "status_code": status_code,
        "snippet": snippet,
    }
    delivery.attempts = [*delivery.attempts, attempt]


def _json(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def _message_fields(stored: dict[str, JsonValue] | None) -> dict[str, str]:
    stored = stored or {}
    return {key: str(stored.get(key, "")) for key in ("title", "line", "url")}


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def chat_message(format_: WebhookFormat, message: Message) -> dict[str, JsonValue]:
    """A Discord or Slack incoming-webhook body: the title linking to the UI, then the
    result line."""
    if format_ == WebhookFormat.DISCORD:
        return {
            "embeds": [{"title": message.title, "description": message.line, "url": message.url}]
        }
    title = _slack_escape(message.title).replace("|", "¦")
    return {"text": f"<{message.url}|{title}>\n{_slack_escape(message.line)}"}


def _retry_after(response: httpx2.Response, now: datetime) -> timedelta | None:
    """The wait a refusal's `Retry-After` asks for, in seconds or as a date, capped at
    MAX_RETRY_AFTER."""
    value = response.headers.get("retry-after")
    if value is None or response.is_success:
        return None
    try:
        wait = timedelta(seconds=float(value))
    except ValueError:
        try:
            wait = parsedate_to_datetime(value) - now
        except TypeError, ValueError:
            return None
    return min(max(wait, timedelta(0)), MAX_RETRY_AFTER)
