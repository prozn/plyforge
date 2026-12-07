"""Webhooks: where admins send the instance's events, and each one's delivery log.

Only an admin signed in by session may see or change them, never with an API token: a
Discord or Slack URL is itself a secret, and a signing secret is shown on creation. For
the same reason the audit log never holds a webhook's URL, only that it was changed."""

import uuid
from http import HTTPStatus

from fastapi import APIRouter
from pydantic import JsonValue
from sqlalchemy import func, select

from plyforge import models
from plyforge.api.deps import AdminSessionAuditor, Db, ServicesDep
from plyforge.api.schemas import (
    NewWebhook,
    PagingQuery,
    Webhook,
    WebhookAttempt,
    WebhookCreate,
    WebhookDelivery,
    WebhookDeliveryPage,
    WebhookPage,
    WebhookSecret,
    WebhookUpdate,
)
from plyforge.api.webhook_events import test_event
from plyforge.audit import CREDENTIAL_SET, of_webhook
from plyforge.problems import RESPONSES, Invalid, Problem, ValidationIssue
from plyforge.webhooks import Occurrence, event_of, new_secret

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"], responses=RESPONSES)


def _not_found(webhook_id: int) -> Problem:
    return Problem(HTTPStatus.NOT_FOUND, "webhook-not-found", f"There is no webhook {webhook_id}.")


async def _find(db: Db, webhook_id: int, *, lock: bool = False) -> models.Webhook:
    webhook = await db.get(models.Webhook, webhook_id, with_for_update=lock)
    if webhook is None:
        raise _not_found(webhook_id)
    return webhook


async def _engine_ids(db: Db, slugs: list[str]) -> list[int]:
    """The Engines' IDs, in the order given, or a validation problem naming each slug no
    Engine has."""
    rows = await db.execute(
        select(models.Engine.slug, models.Engine.id).where(models.Engine.slug.in_(slugs))
    )
    found = dict(rows.all())
    missing = [
        ValidationIssue(
            loc=["body", "engines", i], msg=f"There is no Engine {slug}.", type="engine"
        )
        for i, slug in enumerate(slugs)
        if slug not in found
    ]
    if missing:
        raise Invalid(missing)
    return list(dict.fromkeys(found[slug] for slug in slugs))


async def _view(db: Db, webhook: models.Webhook) -> Webhook:
    rows = await db.execute(
        select(models.Engine.id, models.Engine.slug).where(models.Engine.id.in_(webhook.engine_ids))
    )
    slugs = dict(rows.all())
    return Webhook(
        id=webhook.id,
        name=webhook.name,
        url=webhook.url,
        format=webhook.format,
        event_types=[models.WebhookEventType(t) for t in webhook.event_types],
        engines=[slugs[i] for i in webhook.engine_ids if i in slugs],
        test_types=[models.TestType(t) for t in webhook.test_types],
        enabled=webhook.enabled,
        auto_disabled_at=webhook.auto_disabled_at,
        created_at=webhook.created_at,
    )


@router.get("")
async def list_webhooks(_: AdminSessionAuditor, db: Db, paging: PagingQuery) -> WebhookPage:
    """Every webhook, oldest first."""
    total = await db.scalar(select(func.count()).select_from(models.Webhook)) or 0
    webhooks = await db.scalars(
        select(models.Webhook).order_by(models.Webhook.id).limit(paging.limit).offset(paging.offset)
    )
    return WebhookPage(
        items=[await _view(db, w) for w in webhooks.all()],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.post("", status_code=HTTPStatus.CREATED)
async def create_webhook(
    body: WebhookCreate, db: Db, services: ServicesDep, auditor: AdminSessionAuditor
) -> NewWebhook:
    """Create a webhook. Its signing secret is in this reply only."""
    event_types = body.event_types if body.event_types is not None else models.DEFAULT_EVENTS
    webhook = models.Webhook(
        name=body.name,
        url=str(body.url),
        format=body.format,
        secret=new_secret(),
        event_types=[t.value for t in event_types],
        engine_ids=await _engine_ids(db, body.engines),
        test_types=[t.value for t in dict.fromkeys(body.test_types)],
        enabled=body.enabled,
        created_at=services.clock.now(),
    )
    db.add(webhook)
    await db.flush()
    auditor.record(
        models.AuditAction.WEBHOOK_CREATED,
        of_webhook(webhook),
        details={"format": webhook.format.value},
    )
    await db.commit()
    return NewWebhook(**(await _view(db, webhook)).model_dump(), secret=webhook.secret)


@router.get("/{webhook_id}")
async def get_webhook(webhook_id: int, _: AdminSessionAuditor, db: Db) -> Webhook:
    return await _view(db, await _find(db, webhook_id))


@router.patch("/{webhook_id}")
async def update_webhook(
    webhook_id: int, body: WebhookUpdate, db: Db, auditor: AdminSessionAuditor
) -> Webhook:
    """Change a webhook. Turning it back on clears its Auto-disabled badge."""
    webhook = await _find(db, webhook_id, lock=True)
    before = await _view(db, webhook)
    if body.name is not None:
        webhook.name = body.name
    if body.url is not None:
        webhook.url = str(body.url)
    if body.format is not None:
        webhook.format = body.format
    if body.event_types is not None:
        webhook.event_types = [t.value for t in body.event_types]
    if body.engines is not None:
        webhook.engine_ids = await _engine_ids(db, body.engines)
    if body.test_types is not None:
        webhook.test_types = [t.value for t in dict.fromkeys(body.test_types)]
    if body.enabled is not None:
        if body.enabled and not webhook.enabled:
            webhook.auto_disabled_at = webhook.failing_since = None
        webhook.enabled = body.enabled
    after = await _view(db, webhook)
    old, new = before.model_dump(mode="json"), after.model_dump(mode="json")
    changed: dict[str, JsonValue] = {
        key: {"from": old[key], "to": new[key]}
        for key in ("name", "format", "event_types", "engines", "test_types", "enabled")
        if old[key] != new[key]
    }
    if old["url"] != new["url"]:
        changed["url"] = CREDENTIAL_SET
    if changed:
        auditor.record(models.AuditAction.WEBHOOK_EDITED, of_webhook(webhook), details=changed)
    await db.commit()
    return after


@router.delete("/{webhook_id}", status_code=HTTPStatus.NO_CONTENT)
async def delete_webhook(webhook_id: int, db: Db, auditor: AdminSessionAuditor) -> None:
    """Delete a webhook with its delivery log. Deliveries still pending are dropped."""
    webhook = await _find(db, webhook_id, lock=True)
    auditor.record(models.AuditAction.WEBHOOK_DELETED, of_webhook(webhook))
    await db.delete(webhook)
    await db.commit()


@router.post("/{webhook_id}/secret")
async def regenerate_webhook_secret(
    webhook_id: int, db: Db, auditor: AdminSessionAuditor
) -> WebhookSecret:
    """Replace a webhook's signing secret. The new one is in this reply only; deliveries
    are signed with it from now on, retries included."""
    webhook = await _find(db, webhook_id, lock=True)
    webhook.secret = new_secret()
    auditor.record(models.AuditAction.WEBHOOK_SECRET_REGENERATED, of_webhook(webhook))
    await db.commit()
    return WebhookSecret(secret=webhook.secret)


def _delivery_view(delivery: models.WebhookDelivery) -> WebhookDelivery:
    attempts = [WebhookAttempt.model_validate(a) for a in delivery.attempts]
    last = attempts[-1] if attempts else None
    return WebhookDelivery(
        id=delivery.id,
        event_id=delivery.event_id,
        type=delivery.event.type,
        state=delivery.state,
        created_at=delivery.created_at,
        next_attempt_at=delivery.next_attempt_at,
        status_code=None if last is None else last.status_code,
        snippet=None if last is None else last.snippet,
        attempts=attempts,
    )


@router.post("/{webhook_id}/test", status_code=HTTPStatus.CREATED)
async def send_webhook_test_event(
    webhook_id: int, auditor: AdminSessionAuditor, db: Db, services: ServicesDep
) -> WebhookDelivery:
    """Send a `webhook.test` event to the webhook, whether it is on or off; returns its
    delivery, which the delivery log then follows."""
    webhook = await _find(db, webhook_id)
    occurrence = Occurrence(
        id=uuid.uuid4(), type=models.WebhookEventType.WEBHOOK_TEST, at=services.clock.now()
    )
    queued = event_of(occurrence, test_event(services, webhook, occurrence))
    [delivery] = services.webhooks.queue(db, queued, [webhook], manual=True)
    auditor.record(models.AuditAction.WEBHOOK_TEST_SENT, of_webhook(webhook))
    await db.commit()
    return _delivery_view(delivery)


@router.get("/{webhook_id}/deliveries")
async def list_webhook_deliveries(
    webhook_id: int, _: AdminSessionAuditor, db: Db, paging: PagingQuery
) -> WebhookDeliveryPage:
    """The webhook's delivery log: its deliveries of the last 14 days, newest first."""
    await _find(db, webhook_id)
    mine = models.WebhookDelivery.webhook_id == webhook_id
    total = await db.scalar(select(func.count()).where(mine)) or 0
    deliveries = await db.scalars(
        select(models.WebhookDelivery)
        .where(mine)
        .order_by(models.WebhookDelivery.id.desc())
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return WebhookDeliveryPage(
        items=[_delivery_view(d) for d in deliveries.all()],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.post("/{webhook_id}/deliveries/{delivery_id}/redeliver", status_code=HTTPStatus.CREATED)
async def redeliver_webhook_delivery(
    webhook_id: int,
    delivery_id: int,
    auditor: AdminSessionAuditor,
    db: Db,
    services: ServicesDep,
) -> WebhookDelivery:
    """Send a delivery's event to its webhook again, with the same message ID and payload,
    as a new delivery with fresh attempts."""
    delivery = await db.get(models.WebhookDelivery, delivery_id)
    if delivery is None or delivery.webhook_id != webhook_id:
        raise Problem(
            HTTPStatus.NOT_FOUND,
            "webhook-delivery-not-found",
            f"Webhook {webhook_id} has no delivery {delivery_id}.",
        )
    again = services.webhooks.redeliver(db, delivery)
    auditor.record(
        models.AuditAction.WEBHOOK_REDELIVERED,
        of_webhook(await _find(db, webhook_id)),
        details={"event_id": str(delivery.event_id), "type": delivery.event.type.value},
    )
    await db.commit()
    return _delivery_view(again)
