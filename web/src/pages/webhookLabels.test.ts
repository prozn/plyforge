import { describe, expect, it } from "vitest";
import type { Webhook, WebhookDelivery } from "@/api/generated/model";
import { testTypeLabel } from "./testLabels";
import {
  DEFAULT_EVENTS,
  deliveryLabel,
  filterSummary,
  SUBSCRIBABLE_EVENTS,
  webhookStatus,
} from "./webhookLabels";

const WEBHOOK: Webhook = {
  id: 1,
  name: "chat",
  url: "https://hooks.example/in",
  format: "json",
  event_types: [
    "test.created",
    "test.started",
    "test.finished",
    "test.stopped",
    "test.paused",
    "test.resumed",
    "test.problem",
  ],
  engines: [],
  test_types: [],
  enabled: true,
  auto_disabled_at: null,
  created_at: "2026-01-01T12:00:00Z",
};

function delivery(state: WebhookDelivery["state"], tries: number): WebhookDelivery {
  const attempt = { at: "2026-01-01T12:00:00Z", status_code: 500, snippet: "" };
  return {
    id: 1,
    event_id: "e",
    type: "test.created",
    state,
    created_at: "2026-01-01T12:00:00Z",
    next_attempt_at: null,
    status_code: null,
    snippet: null,
    attempts: Array.from({ length: tries }, () => attempt),
  };
}

describe("webhookStatus", () => {
  it("says the instance turned off a failing webhook, over plain off", () => {
    expect(
      webhookStatus({ ...WEBHOOK, enabled: false, auto_disabled_at: "2026-01-02T12:00:00Z" }),
    ).toBe("Auto-disabled");
    expect(webhookStatus({ ...WEBHOOK, enabled: false })).toBe("Off");
    expect(webhookStatus(WEBHOOK)).toBe("On");
  });
});

describe("deliveryLabel", () => {
  it("names a pending delivery that has failed once as retrying", () => {
    expect(deliveryLabel(delivery("pending", 0))).toBe("Pending");
    expect(deliveryLabel(delivery("pending", 1))).toBe("Retrying");
    expect(deliveryLabel(delivery("succeeded", 1))).toBe("Delivered");
    expect(deliveryLabel(delivery("failed", 6))).toBe("Failed after 6 attempts");
  });
});

describe("filterSummary", () => {
  it("names all the events of a kind, or counts them", () => {
    const summary = (event_types: Webhook["event_types"]) =>
      filterSummary({ ...WEBHOOK, event_types }, testTypeLabel);
    const datagen = SUBSCRIBABLE_EVENTS.filter((type) => type.startsWith("datagen_run."));

    expect(summary(SUBSCRIBABLE_EVENTS)).toBe("All events");
    expect(summary(DEFAULT_EVENTS)).toBe("Test and Datagen run events");
    expect(datagen).toHaveLength(7);
    expect(summary(datagen)).toBe("Datagen run events");
    expect(summary(["test.created", ...datagen])).toBe("8 events");
  });

  it("names the test events, then the Engine and test-type filters", () => {
    expect(filterSummary(WEBHOOK, testTypeLabel)).toBe("Test events");
    expect(
      filterSummary({ ...WEBHOOK, engines: ["stub"], test_types: ["sprt"] }, testTypeLabel),
    ).toBe("Test events · stub · SPRT");
    expect(filterSummary({ ...WEBHOOK, event_types: ["worker.offline"] }, testTypeLabel)).toBe(
      "1 event",
    );
  });
});
