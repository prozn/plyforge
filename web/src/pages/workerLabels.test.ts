import { describe, expect, it } from "vitest";
import type { Block, TestWorker } from "@/api/generated/plyforge";
import { workerStatusLabel } from "./workerLabels";

function worker(overrides: Partial<TestWorker>): TestWorker {
  return {
    id: "0b5e4c3a-0000-4000-8000-000000000001",
    name: "box-1",
    owner: "ada",
    cpu: null,
    threads: 4,
    nps_factor: 1,
    pairs: 0,
    status: "idle",
    block: null,
    last_report_at: null,
    ...overrides,
  };
}

describe("workerStatusLabel", () => {
  it("names a playing or idle worker's status", () => {
    expect(workerStatusLabel(worker({ status: "playing" }))).toBe("Playing");
    expect(workerStatusLabel(worker({ status: "idle" }))).toBe("Idle");
  });

  it("gives a bench mismatch's side, expected and reported benches", () => {
    const blocked = worker({
      status: "blocked",
      block: {
        reason: "bench_mismatch",
        side: "dev",
        expected: 7654321,
        reported: [111, 111],
        nps_factor: null,
        detail: null,
        since: "2026-01-01T12:00:00Z",
      },
    });
    expect(workerStatusLabel(blocked)).toBe("Blocked: Dev bench 111, expected 7,654,321");
  });

  it("lists every slot's bench when they disagree", () => {
    const blocked = worker({
      status: "blocked",
      block: {
        reason: "bench_mismatch",
        side: "base",
        expected: null,
        reported: [5, 6],
        nps_factor: null,
        detail: null,
        since: "2026-01-01T12:00:00Z",
      },
    });
    expect(workerStatusLabel(blocked)).toBe("Blocked: Base bench 5, 6 differs between slots");
  });

  it("says which side's bench failed and how", () => {
    const block: Block = {
      reason: "bench_failed",
      side: "dev",
      expected: null,
      reported: null,
      nps_factor: null,
      detail: "stub-1234 bench exited with 1",
      since: "2026-01-01T12:00:00Z",
    };
    expect(workerStatusLabel(worker({ status: "blocked", block }))).toBe(
      "Blocked: Dev bench failed: stub-1234 bench exited with 1",
    );
  });

  it("shows a too slow worker's factor", () => {
    const slow = worker({
      status: "blocked",
      block: {
        reason: "too_slow",
        side: null,
        expected: null,
        reported: null,
        nps_factor: 4,
        detail: null,
        since: "2026-01-01T12:00:00Z",
      },
    });
    expect(workerStatusLabel(slow)).toBe("Too slow: NPS factor 4.00");
  });
});
