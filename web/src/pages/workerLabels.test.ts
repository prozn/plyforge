import { describe, expect, it } from "vitest";
import type { Block, TestWorker, WorkerTest } from "@/api/generated/model";
import {
  coreUseLabel,
  cpuListLabel,
  disabledLabel,
  laneLabel,
  leaseLabel,
  npsLabel,
  problemLabel,
  workerComparison,
  workerStatusLabel,
} from "./workerLabels";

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
    disabled: null,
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

describe("coreUseLabel", () => {
  const cls = (name: string, cores: number, in_use: number) => ({
    name,
    cores,
    cpus: cores,
    in_use,
    cpu_list: null,
  });

  it("counts one class's cores plainly", () => {
    expect(coreUseLabel([cls("all cores", 16, 16)])).toBe("16 of 16 cores");
  });

  it("names hybrid classes by their short names", () => {
    expect(coreUseLabel([cls("P-cores", 8, 8), cls("E-cores", 16, 0)])).toBe("8 of 8P+16E cores");
    expect(coreUseLabel([cls("Performance", 10, 10), cls("Efficiency", 4, 2)])).toBe(
      "12 of 10P+4E cores",
    );
    expect(
      coreUseLabel([cls("P-cores", 6, 6), cls("E-cores", 8, 0), cls("LP E-cores", 2, 0)]),
    ).toBe("6 of 6P+8E+2LPE cores");
  });

  it("names classes it doesn't know by speed, fastest first", () => {
    expect(coreUseLabel([cls("efficiency class 1", 8, 8), cls("efficiency class 0", 16, 0)])).toBe(
      "8 of 8P+16E cores",
    );
  });

  it("says nothing without classes", () => {
    expect(coreUseLabel([])).toBeNull();
  });
});

describe("problemLabel", () => {
  it("counts the tests a worker is Blocked from", () => {
    expect(problemLabel("blocked", 3)).toBe("Blocked ×3");
  });

  it("names every other problem", () => {
    expect(problemLabel("mixed_core_classes", 0)).toBe("Mixed core types");
    expect(problemLabel("topology_unknown", 0)).toBe("Topology unknown");
    expect(problemLabel("uneven_speed", 0)).toBe("Uneven speed");
    expect(problemLabel("too_slow", 0)).toBe("Too slow");
    expect(problemLabel("out_of_date", 0)).toBe("Out of date");
    expect(problemLabel("needs_upgrade", 0)).toBe("Needs upgrade");
  });
});

describe("npsLabel", () => {
  it("shortens nodes per second", () => {
    expect(npsLabel(1_718_000)).toBe("1.72M");
    expect(npsLabel(302_000)).toBe("302k");
    expect(npsLabel(950)).toBe("950");
  });
});

describe("cpuListLabel", () => {
  it("joins runs of CPUs into ranges, in slot order", () => {
    expect(cpuListLabel([0, 2, 4, 5, 6, 12])).toBe("0,2,4-6,12");
    expect(cpuListLabel([3, 2, 1])).toBe("3,2,1");
    expect(cpuListLabel([7])).toBe("7");
  });
});

describe("laneLabel", () => {
  it("names a Lane by its slots and CPUs", () => {
    expect(laneLabel({ slots: 1, threads: 1, cpu_list: [3] })).toBe("1 slot · CPU 3");
    expect(laneLabel({ slots: 4, threads: 8, cpu_list: [0, 1, 2, 3, 8, 9, 10, 11] })).toBe(
      "4 slots · CPUs 0-3,8-11",
    );
  });

  it("counts the threads of a Lane whose worker can't pin", () => {
    expect(laneLabel({ slots: 1, threads: 1, cpu_list: null })).toBe("1 slot · 1 thread");
    expect(laneLabel({ slots: 1, threads: 2, cpu_list: null })).toBe("1 slot · 2 threads");
  });
});

describe("leaseLabel", () => {
  const now = Date.parse("2026-12-23T10:00:00Z");

  it("says how long a lease has left", () => {
    expect(leaseLabel("2026-12-23T10:05:00Z", now)).toBe("5 min left");
    expect(leaseLabel("2026-12-23T10:01:10Z", now)).toBe("2 min left");
    expect(leaseLabel("2026-12-23T10:00:42Z", now)).toBe("42s left");
  });

  it("says a lease ran out until the page refreshes", () => {
    expect(leaseLabel("2026-12-23T09:59:59Z", now)).toBe("ran out");
  });
});

describe("disabledLabel", () => {
  it("says who disabled the worker and why", () => {
    const disabled = {
      reason: "flaky RAM",
      by: "ada",
      level: "approver" as const,
      since: "2026-12-07T10:00:00Z",
    };
    expect(disabledLabel(disabled)).toBe("Disabled by ada: flaky RAM");
  });
});

describe("workerComparison", () => {
  const test: WorkerTest = {
    id: 7,
    type: "sprt",
    state: "running",
    verdict: null,
    title: "",
    engine: "stub",
    dev_ref: "patch",
    base_ref: "main",
    spsa_parameters: null,
  };

  it("names a test by Dev vs Base, as the dashboard does", () => {
    expect(workerComparison(test)).toEqual({ kind: "refs", dev: "patch", base: "main" });
  });

  it("names an SPSA test by its Revision and the parameters it tunes", () => {
    const spsa: WorkerTest = { ...test, type: "spsa", title: "Tune", spsa_parameters: 3 };
    expect(workerComparison(spsa)).toEqual({
      kind: "spsa",
      title: "Tune",
      revision: "patch",
      tuning: "tuning 3 params",
    });
  });
});
