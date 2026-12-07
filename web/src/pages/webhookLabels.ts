import type {
  DeliveryState,
  TestType,
  Webhook,
  WebhookDelivery,
  WebhookEventType,
  WebhookFormat,
} from "@/api/generated/model";

/** The events a webhook may be told of, in the order the form lists them. */
export const EVENT_LABELS: Record<Exclude<WebhookEventType, "webhook.test">, string> = {
  "test.created": "Test created",
  "test.started": "Test started",
  "test.finished": "Test finished",
  "test.stopped": "Test stopped",
  "test.paused": "Test paused",
  "test.resumed": "Test resumed",
  "test.problem": "Test problem",
  "worker.disabled": "Worker disabled",
  "worker.enabled": "Worker re-enabled",
  "worker.offline": "Worker offline",
};

export type SubscribableEvent = keyof typeof EVENT_LABELS;

export const SUBSCRIBABLE_EVENTS = Object.keys(EVENT_LABELS).filter(
  (type): type is SubscribableEvent => Object.hasOwn(EVENT_LABELS, type),
);

/** What a new webhook is told of unless the admin chooses: every test event. */
export const DEFAULT_EVENTS = SUBSCRIBABLE_EVENTS.filter((type) => type.startsWith("test."));

/** An event type's label, the test event's included. */
export function eventLabel(type: WebhookEventType): string {
  return type === "webhook.test" ? "Test event" : EVENT_LABELS[type];
}

export const FORMAT_LABELS: Record<WebhookFormat, string> = {
  json: "Generic JSON (signed)",
  discord: "Discord",
  slack: "Slack",
};

export const FORMATS = Object.keys(FORMAT_LABELS).filter((format): format is WebhookFormat =>
  Object.hasOwn(FORMAT_LABELS, format),
);

export const TEST_TYPES: TestType[] = ["sprt", "fixed_games", "spsa"];

/** A webhook's state as its badge says it: on, off, or turned off by the instance. */
export function webhookStatus(webhook: Webhook): string {
  if (webhook.auto_disabled_at !== null) return "Auto-disabled";
  return webhook.enabled ? "On" : "Off";
}

const DELIVERY_LABELS: Record<DeliveryState, string> = {
  pending: "Pending",
  succeeded: "Delivered",
  failed: "Failed",
};

/** A delivery's state, with how many attempts it took once it has more than one. */
export function deliveryLabel(delivery: WebhookDelivery): string {
  const label =
    delivery.state === "pending" && delivery.attempts.length > 0
      ? "Retrying"
      : DELIVERY_LABELS[delivery.state];
  const tries = delivery.attempts.length;
  return tries > 1 ? `${label} after ${tries} attempts` : label;
}

/** What a webhook's filters let through, in a line: `Test events · stub · SPRT`. */
export function filterSummary(webhook: Webhook, typeLabel: (type: TestType) => string): string {
  const events = webhook.event_types;
  const all = (prefix: string) =>
    SUBSCRIBABLE_EVENTS.filter((t) => t.startsWith(prefix)).every((t) => events.includes(t));
  const parts = [
    all("test.") && all("worker.")
      ? "All events"
      : all("test.") && events.every((t) => t.startsWith("test."))
        ? "Test events"
        : `${events.length} event${events.length === 1 ? "" : "s"}`,
  ];
  if (webhook.engines.length > 0) parts.push(webhook.engines.join(", "));
  if (webhook.test_types.length > 0) parts.push(webhook.test_types.map(typeLabel).join(", "));
  return parts.join(" · ");
}
