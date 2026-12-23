// @vitest-environment happy-dom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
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
import { makeRouter } from "@/router";

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

const NOW = Date.parse("2026-12-23T10:00:00Z");

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  localStorage.clear();
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const ME: User = { username: "bea", role: "admin", status: "active" };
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
  window.history.pushState({}, "", path);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = makeRouter(queryClient);
  await act(async () =>
    root.render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    ),
  );
  for (let round = 0; round < 10; round += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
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
});

describe("the worker page", () => {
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
