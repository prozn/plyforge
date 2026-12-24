// @vitest-environment happy-dom
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  LiveBatch,
  User,
  UserProfile,
  WorkerDetail,
  WorkerRow,
  WorkerTest,
  WorkerTotals,
} from "@/api/generated/model";
import { container } from "@/testing/dom";
import { openPath } from "@/testing/page";

const NOW = Date.parse("2026-12-23T10:00:00Z");

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"], now: NOW });
  localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
});

const ME: User = { username: "bea", role: "admin", status: "active", datagen_permission: false };
const ID = "cafe1234-0000-4000-8000-000000000001";

const SPSA_TEST: WorkerTest = {
  id: 7,
  type: "spsa",
  state: "running",
  verdict: null,
  title: "Tune LMR",
  engine: "stub",
  dev_ref: "main",
  base_ref: "main",
  spsa_parameters: 3,
};

const IDLE: WorkerRow = {
  id: ID,
  name: "forge-01",
  owner: "ada",
  token_label: "home lab",
  token_revoked: false,
  state: "idle",
  current_test: null,
  live_batch_count: 0,
  cpu: null,
  os: "linux",
  arch: "x86_64",
  threads: 8,
  core_classes: [],
  bench_nps: null,
  version: "1.0.0",
  out_of_date: false,
  games_7d: 0,
  last_seen_at: "2026-12-18T12:00:00Z",
  block_count: 0,
  problems: [],
  disabled: null,
};

/** The row of a worker playing `batches` Batches of the tuning test. */
function playing(batches: number): WorkerRow {
  return { ...IDLE, state: "playing", current_test: SPSA_TEST, live_batch_count: batches };
}

function liveBatch(id: number, overrides: Partial<LiveBatch> = {}): LiveBatch {
  return {
    id,
    test: SPSA_TEST,
    pairs: 14,
    finished_pairs: 0,
    wins: 0,
    losses: 0,
    draws: 0,
    created_at: new Date(NOW - 42_000).toISOString(),
    reported_at: null,
    slots: 1,
    threads: 1,
    cpu_list: [id],
    lease_expires_at: new Date(NOW + 4 * 60_000).toISOString(),
    ...overrides,
  };
}

function detail(row: WorkerRow, overrides: Partial<WorkerDetail> = {}): WorkerDetail {
  return {
    ...row,
    created_at: "2026-12-01T12:00:00Z",
    cpus: 8,
    ram_mb: null,
    syzygy: null,
    tools: {},
    cpu_flags: [],
    cpu_list: null,
    topology_known: false,
    slot_speeds: null,
    blocks: [],
    may_retry_all: false,
    may_disable: false,
    may_enable: false,
    contribution: {
      games: 0,
      games_7d: 0,
      games_30d: 0,
      cpu_hours: 0,
      games_per_day: Array.from({ length: 30 }, () => 0),
    },
    live_batches: [],
    batches: [],
    ...overrides,
  };
}

const TOTALS: WorkerTotals = {
  connected: 1,
  playing: 1,
  threads_busy: 8,
  blocked: 0,
  out_of_date: 0,
  needs_upgrade: 0,
  server_version: "1.0.0",
};

const ADA: UserProfile = {
  username: "ada",
  role: "member",
  status: "active",
  active_workers: 1,
  games: 0,
  games_7d: 0,
  games_30d: 0,
  games_per_day: Array.from({ length: 30 }, () => 0),
  cpu_hours: 0,
  engines: 0,
  owned_engines: [],
  positions: 1_234_567,
  tests: 0,
  tokens: [],
  workers: [],
  joined_at: "2026-12-01T12:00:00Z",
};

/** An event stream that never says anything. */
class SilentStream {
  addEventListener() {}
  close() {}
}

/** Opens `path` on an instance that has the one worker. */
async function openPage(path: string, worker: WorkerDetail) {
  vi.stubGlobal("EventSource", SilentStream);
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input) => {
      const url = new URL(String(input), "http://plyforge.test");
      if (url.pathname === "/api/v1/me") return Response.json(ME);
      if (url.pathname === "/api/v1/workers/totals") return Response.json(TOTALS);
      if (url.pathname === `/api/v1/workers/${ID}`) return Response.json(worker);
      if (url.pathname === "/api/v1/users/ada") return Response.json({ ...ADA, workers: [worker] });
      if (url.pathname === "/api/v1/tests") {
        return Response.json({ items: [], total: 0, limit: 10, offset: 0 });
      }
      if (url.pathname === "/api/v1/workers") {
        const items = url.searchParams.get("section") === "active" ? [worker] : [];
        return Response.json({ items, total: items.length, limit: 50, offset: 0 });
      }
      return Response.json({ title: "Not Found", status: 404 }, { status: 404 });
    }),
  );
  await openPath(path);
}

const find = (testId: string) => container.querySelector(`[data-testid="${testId}"]`);

/** The text of each cell of the table's body, row by row. */
function cells(testId: string): (string | null)[][] {
  return [...(find(testId)?.querySelectorAll("tbody tr") ?? [])].map((row) =>
    [...row.querySelectorAll("td")].map((cell) => cell.textContent),
  );
}

describe("the workers list", () => {
  it("counts the Batches a worker plays beside their test", async () => {
    await openPage("/workers", detail(playing(8)));

    expect(find("worker-row")?.textContent).toContain("#7 Tune LMR");
    expect(find("worker-row")?.textContent).toContain("8 batches");
  });

  it("names only the test of a worker with one Batch", async () => {
    await openPage("/workers", detail(playing(1)));

    expect(find("worker-row")?.textContent).toContain("#7 Tune LMR");
    expect(find("worker-row")?.textContent).not.toContain("batch");
  });
});

describe("a user page", () => {
  it("counts the Batches each worker plays", async () => {
    await openPage("/users/ada", detail(playing(8)));

    expect(container.textContent).toContain("#7 Tune LMR8 batches");
  });

  it("shows the positions their workers generated", async () => {
    await openPage("/users/ada", detail(IDLE));

    expect(find("contribution")?.textContent).toContain("Positions generated1,234,567");
  });
});

describe("the worker page", () => {
  it("leaves out positions, which only a user page counts", async () => {
    await openPage(`/workers/${ID}`, detail(IDLE));

    expect(find("contribution")?.textContent).not.toContain("Positions");
  });

  it("lists every live Batch with its Lane, test, pairs and lease", async () => {
    // More than the 10 Batches the history keeps to.
    const batches = Array.from({ length: 12 }, (_, i) => liveBatch(i));
    batches[1] = liveBatch(1, { finished_pairs: 8, wins: 5, losses: 4, draws: 7 });
    await openPage(`/workers/${ID}`, detail(playing(12), { live_batches: batches }));

    const rows = cells("worker-live-batches");
    expect(rows.map(([batch]) => batch)).toEqual(batches.map((b) => String(b.id)));
    expect(rows[1]).toEqual([
      "1",
      "1 slot · CPU 1",
      expect.stringContaining("#7"),
      "8 / 14",
      "+5 −4 =7",
      "4 min left",
      "42s ago",
    ]);
    expect(container.textContent).toContain("12 batches");
  });

  it("counts a quiet worker's lease down", async () => {
    await openPage(`/workers/${ID}`, detail(playing(1), { live_batches: [liveBatch(0)] }));

    act(() => vi.advanceTimersByTime(150_000));

    expect(cells("worker-live-batches")[0]?.slice(-2)).toEqual(["2 min left", "3 min ago"]);
  });

  it("lists the live Batches an offline worker still holds", async () => {
    const worker: WorkerRow = { ...playing(2), state: "offline" };
    await openPage(
      `/workers/${ID}`,
      detail(worker, { live_batches: [liveBatch(0), liveBatch(1)] }),
    );

    expect(cells("worker-live-batches").map(([batch]) => batch)).toEqual(["0", "1"]);
    expect(container.textContent).toContain("offline · last seen");
  });

  it("shows no live Batches for an idle worker, and its history", async () => {
    const { slots, threads, cpu_list, lease_expires_at, ...left } = liveBatch(3);
    await openPage(
      `/workers/${ID}`,
      detail(IDLE, { batches: [{ ...left, status: "superseded" }] }),
    );

    expect(find("worker-live-batches")).toBeNull();
    expect(cells("worker-batches")[0]?.[4]).toBe("left for a newer batch (+0 −0 =0)");
  });
});
