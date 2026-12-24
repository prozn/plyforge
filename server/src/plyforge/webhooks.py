"""Outgoing webhooks: an outbox in Postgres, drained by a background task (ADR 0002).

A change that matters to webhooks calls `Webhooks.emit` in its own transaction, which
renders the event's payload there and then, by a `Render` the API supplies, and queues
one delivery per matching webhook. So an event is kept exactly when its change is, with
a snapshot of that moment that every webhook and every retry send, and no request waits
on a receiver. The background task looks for due deliveries every POLL_SECONDS:
webhooks need not be instant.

Generic JSON deliveries are signed per Standard Webhooks
(https://www.standardwebhooks.com/); Discord and Slack ones are not, since their URL is
itself the secret.
"""

import base64
import hashlib
import hmac
import json
import logging
import math
import secrets
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2
from sqlalchemy import delete, exists, select

from plyforge import audit
from plyforge.models import (
    AuditAction,
    DatagenRun,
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

    from plyforge.clock import Clock
    from plyforge.db import Database

logger = logging.getLogger(__name__)

SECRET_PREFIX = "whsec_"  # noqa: S105  # the prefix Standard Webhooks gives secrets
SECRET_BYTES = 24
# How long one attempt may take, and how many attempts a delivery gets.
TIMEOUT_SECONDS = 10.0
ATTEMPTS = 6
# The wait after each failed attempt but the last, doubling: about an hour in all.
BACKOFF = tuple(timedelta(minutes=2**n) for n in range(1, ATTEMPTS))
# The longest a receiver's `Retry-After` may put off the next attempt.
MAX_RETRY_AFTER = timedelta(hours=1)
# A webhook whose deliveries have only failed for this long is turned off.
FAILING_LIMIT = timedelta(hours=24)
# How long the delivery log keeps a delivery.
DELIVERY_LOG = timedelta(days=14)
# The longest embed title Discord accepts.
DISCORD_TITLE_LENGTH = 256
# How much of a response body the delivery log keeps.
SNIPPET_LENGTH = 500
# How often the background task looks for due deliveries and offline workers.
POLL_SECONDS = 10.0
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
class Occurrence:
    """Something that just happened, to be rendered for the webhooks it matched."""

    id: uuid.UUID
    type: WebhookEventType
    at: datetime
    test_id: int | None = None
    run_id: int | None = None
    worker_id: uuid.UUID | None = None
    # What only the moment knew, such as who stopped a test.
    details: dict[str, JsonValue] = field(default_factory=dict)


@dataclass(frozen=True)
class Rendered:
    """An event's payload: the Generic JSON envelope, and its chat message."""

    envelope: dict[str, JsonValue]
    message: Message


# Renders an occurrence from what it is about as it stands, in the transaction of its
# change; None if that is gone.
type Render = Callable[[AsyncSession, Occurrence], Awaitable[Rendered | None]]


def matches(webhook: Webhook, type_: WebhookEventType, work: Test | DatagenRun | None) -> bool:
    """Whether an enabled webhook is told of an event: its types include it, and the test or
    Datagen run it is about, if any, passes its Engine filter, and a test its test-type
    filter too."""
    if not webhook.enabled or type_.value not in webhook.event_types:
        return False
    if work is None:
        return True
    if isinstance(work, DatagenRun):
        return not webhook.engine_ids or work.engine_id in webhook.engine_ids
    engines = {work.dev_engine_id, work.base_engine_id}
    if webhook.engine_ids and not engines.intersection(webhook.engine_ids):
        return False
    return not webhook.test_types or work.type.value in webhook.test_types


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
        self,
        clock: Clock,
        render: Render,
        transport: httpx2.AsyncBaseTransport | None = None,
        poll_seconds: float | None = POLL_SECONDS,
        timeout_seconds: float = TIMEOUT_SECONDS,
    ) -> None:
        self._clock = clock
        self._render = render
        self._transport = transport
        # How often the background task delivers; None for never, when something else
        # runs each pass, as tests do.
        self.poll_seconds = poll_seconds
        # The most one attempt may take, from connecting to the end of the response.
        self._timeout_seconds = timeout_seconds

    async def emit(
        self,
        db: AsyncSession,
        type_: WebhookEventType,
        *,
        work: Test | DatagenRun | None = None,
        worker: Worker | None = None,
        details: dict[str, JsonValue] | None = None,
    ) -> None:
        """Queue an event for every webhook it matches, rendered as things stand in this
        transaction, to be committed with the change it tells of. It is delivered once
        that commits."""
        webhooks = await db.scalars(select(Webhook).where(Webhook.enabled))
        matched = [w for w in webhooks if matches(w, type_, work)]
        if not matched:
            return
        occurrence = Occurrence(
            id=uuid.uuid4(),
            type=type_,
            at=self._clock.now(),
            test_id=work.id if isinstance(work, Test) else None,
            run_id=work.id if isinstance(work, DatagenRun) else None,
            worker_id=None if worker is None else worker.id,
            details=details or {},
        )
        rendered = await self._render(db, occurrence)
        if rendered is None:
            logger.warning("Not sending %s: what it is about is gone", type_.value)
            return
        self.queue(db, event_of(occurrence, rendered), matched)

    def queue(
        self,
        db: AsyncSession,
        queued: WebhookEvent,
        webhooks: list[Webhook],
        *,
        manual: bool = False,
    ) -> list[WebhookDelivery]:
        """Queue a rendered event for each of `webhooks`. A `manual` delivery,
        which an admin asked for, is sent even to a webhook that is turned off."""
        db.add(queued)
        deliveries = [self._delivery(webhook.id, queued, manual=manual) for webhook in webhooks]
        db.add_all(deliveries)
        return deliveries

    def redeliver(self, db: AsyncSession, delivery: WebhookDelivery) -> WebhookDelivery:
        """Queue a delivery's event again for its webhook, with fresh attempts, even if
        the webhook is turned off."""
        again = self._delivery(delivery.webhook_id, delivery.event, manual=True)
        db.add(again)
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

    async def deliver_due(self, database: Database) -> None:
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
                tasks.start_soon(self._attempt, database, http, limiter, delivery_id)

    async def _attempt(
        self,
        database: Database,
        http: httpx2.AsyncClient,
        limiter: anyio.CapacityLimiter,
        delivery_id: int,
    ) -> None:
        async with limiter:
            try:
                request = await self._prepare(database, delivery_id)
                if request is None:
                    return
                outcome = await self._send(http, request)
                await self._record(database, delivery_id, outcome)
            except Exception:
                logger.exception("Delivering webhook delivery %d failed", delivery_id)

    async def _prepare(self, database: Database, delivery_id: int) -> _Request | None:
        """The delivery's request; None if it is no longer to be sent."""
        async with database.session() as db:
            delivery = await db.get(WebhookDelivery, delivery_id)
            if delivery is None or delivery.state != DeliveryState.PENDING:
                return None
            webhook = await db.get_one(Webhook, delivery.webhook_id)
            if not webhook.enabled and not delivery.manual:
                self._give_up(delivery, "Not sent: the webhook was turned off.")
                await db.commit()
                return None
            return self._request(webhook, delivery.event)

    def _request(self, webhook: Webhook, queued: WebhookEvent) -> _Request:
        headers = {"content-type": "application/json", "user-agent": "Plyforge-Webhooks"}
        if webhook.format == WebhookFormat.JSON:
            body = _json(queued.envelope)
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
        """Send the request, giving up once the whole attempt has taken TIMEOUT_SECONDS:
        the client's own timeouts are per read, so a receiver sending its answer a byte
        at a time would never trip them."""
        try:
            with anyio.fail_after(self._timeout_seconds):
                response = await http.post(
                    request.url, content=request.body, headers=request.headers
                )
        except TimeoutError, httpx2.TimeoutException:
            return _Outcome(
                ok=False,
                status_code=None,
                snippet=f"Timed out after {self._timeout_seconds:g} s.",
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
                    wait = outcome.retry_after
                    if wait is None:
                        wait = BACKOFF[tries - 1]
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


def event_of(occurrence: Occurrence, rendered: Rendered) -> WebhookEvent:
    """The outbox row of a rendered occurrence."""
    return WebhookEvent(
        id=occurrence.id,
        type=occurrence.type,
        at=occurrence.at,
        envelope=rendered.envelope,
        message=asdict(rendered.message),
    )


def _message_fields(stored: dict[str, JsonValue]) -> dict[str, str]:
    return {key: str(stored.get(key, "")) for key in ("title", "line", "url")}


def _cut(text: str, length: int) -> str:
    return text if len(text) <= length else text[: length - 1] + "…"


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def chat_message(format_: WebhookFormat, message: Message) -> dict[str, JsonValue]:
    """A Discord or Slack incoming-webhook body: the title linking to the UI, then the
    result line."""
    if format_ == WebhookFormat.DISCORD:
        title = _cut(message.title, DISCORD_TITLE_LENGTH)
        return {"embeds": [{"title": title, "description": message.line, "url": message.url}]}
    title = _slack_escape(message.title).replace("|", "¦")
    return {"text": f"<{message.url}|{title}>\n{_slack_escape(message.line)}"}


def _retry_after(response: httpx2.Response, now: datetime) -> timedelta | None:
    """The wait a refusal's `Retry-After` asks for, in seconds or as a date, between
    none and MAX_RETRY_AFTER."""
    value = response.headers.get("retry-after")
    if value is None or response.is_success:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(value) - now).total_seconds()
        except TypeError, ValueError:
            return None
    if math.isnan(seconds):
        return None
    # Clamped as a number first: a huge one is past what a timedelta holds.
    return timedelta(seconds=min(max(seconds, 0.0), MAX_RETRY_AFTER.total_seconds()))
