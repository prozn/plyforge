import { describe, expect, it } from "vitest";
import type { TestWorker } from "@/api/generated/plyforge";
import { benchNote, workerStatusLabel } from "./benchLabels";

describe("benchNote", () => {
  it("says the commit's bench is used when none is typed", () => {
    expect(benchNote("", 1234567)).toEqual({
      text: "From the commit: Bench 1,234,567.",
      warning: false,
    });
  });

  it("warns when the typed bench differs from the commit's", () => {
    expect(benchNote("111", 1234567)).toEqual({
      text: "The commit says Bench 1,234,567. The bench typed here wins.",
      warning: true,
    });
  });

  it("is quiet when the typed bench matches", () => {
    expect(benchNote("1234567", 1234567)).toEqual({
      text: "Matches the commit.",
      warning: false,
    });
  });

  it("asks for a bench when the commit has none", () => {
    expect(benchNote("", null)).toEqual({
      text: "The commit has no Bench: line. Type its bench.",
      warning: true,
    });
    expect(benchNote("42", null)).toEqual({
      text: "The commit has no Bench: line.",
      warning: false,
    });
  });

  it("says nothing before the commit is known", () => {
    expect(benchNote("", undefined)).toBeNull();
  });
});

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
        since: "2026-01-01T12:00:00Z",
      },
    });
    expect(workerStatusLabel(blocked)).toBe("Blocked: Base bench 5, 6 differs between slots");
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
        since: "2026-01-01T12:00:00Z",
      },
    });
    expect(workerStatusLabel(slow)).toBe("Too slow: NPS factor 4.00");
  });
});
