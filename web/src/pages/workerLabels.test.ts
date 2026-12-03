import { describe, expect, it } from "vitest";
import type { Block, TestWorker } from "@/api/generated/model";
import { workerStatusLabel } from "./workerLabels";

function worker(overrides: Partial<TestWorker>): TestWorker {
  return {
    id: "0b5e4c3a-0000-4000-8000-000000000001",
    name: "box-1",
    owner: "ada",
    cpu: null,
    threads: 4,
    nps_factor: 1,
    compiler: null,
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
        time_forfeits: null,
        games: null,
        file: null,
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
        time_forfeits: null,
        games: null,
        file: null,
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
      time_forfeits: null,
      games: null,
      file: null,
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
        time_forfeits: null,
        games: null,
        file: null,
        since: "2026-01-01T12:00:00Z",
      },
    });
    expect(workerStatusLabel(slow)).toBe("Too slow: NPS factor 4.00");
  });
});

describe("workerStatusLabel for failed builds and time losses", () => {
  const block: Block = {
    reason: "build_failed",
    side: "base",
    expected: null,
    reported: null,
    nps_factor: null,
    detail: "make -j exited with 2",
    time_forfeits: null,
    games: null,
    file: null,
    since: "2026-01-01T12:00:00Z",
  };

  it("says which side's build failed and how", () => {
    expect(workerStatusLabel(worker({ status: "blocked", block }))).toBe(
      "Blocked: Base build failed: make -j exited with 2",
    );
  });

  it("gives a worker's time forfeits as a share of its games", () => {
    const losses: Block = {
      ...block,
      reason: "time_losses",
      side: null,
      detail: null,
      time_forfeits: 3,
      games: 42,
    };
    expect(workerStatusLabel(worker({ status: "blocked", block: losses }))).toBe(
      "Blocked: 3 time forfeits in 42 games (7.1%)",
    );
  });

  it("names the file a worker couldn't fetch or verify, and what went wrong", () => {
    const block: Block = {
      reason: "file_failed",
      side: null,
      expected: null,
      reported: null,
      nps_factor: null,
      detail: "SHA-256 mismatch: got 0f1e2d",
      time_forfeits: null,
      games: null,
      file: "3a7bd3e2360a3d29eea436fcfb7e44c735d117c42d1c1835420b6b9942dd4f1b",
      since: "2026-01-01T12:00:00Z",
    };
    expect(workerStatusLabel(worker({ status: "blocked", block }))).toBe(
      "Blocked: file 3a7bd3e2360a failed: SHA-256 mismatch: got 0f1e2d",
    );
  });
});
