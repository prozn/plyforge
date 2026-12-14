import { afterEach, describe, expect, it, vi } from "vitest";
import type { Test } from "@/api/generated/model";
import { pagedResponse } from "@/api/pagedResponse";
import { listAllActiveTests } from "./Dashboard";

afterEach(() => {
  vi.unstubAllGlobals();
});

function makeTest(id: number): Test {
  return {
    id,
    type: "fixed_games",
    state: "running",
    engine: "stub",
    base_engine: "stub",
    author: "ada",
    save_pgns: false,
    pgns: { games: 0, bytes: 0, deleted: false },
    dev_profile: "default",
    base_profile: "default",
    book: null,
    dev_network: null,
    base_network: null,
    dev: { ref: "patch", sha: "a".repeat(40), bench: null, bench_typed: false },
    base: { ref: "main", sha: "b".repeat(40), bench: null, bench_typed: false },
    tc: "10+0.1",
    reference_nps: 1_000_000,
    scale_method: "base",
    dev_threads: 1,
    base_threads: 1,
    dev_hash: null,
    base_hash: null,
    dev_options: "",
    base_options: "",
    syzygy: null,
    resign: null,
    draw: null,
    priority: 0,
    throughput: 100,
    games: 200,
    sprt: null,
    spsa: null,
    spsa_progress: null,
    verdict: null,
    results: { games: 0, wins: 0, losses: 0, draws: 0, pentanomial: [0, 0, 0, 0, 0] },
    endings: {
      normal: 0,
      adjudication: 0,
      time_forfeit: 0,
      illegal_move: 0,
      disconnect: 0,
      stall: 0,
      interrupted: 0,
    },
    stats: null,
    llr_trend: null,
    elo_trend: null,
    workers: 0,
    build_failing: false,
    eta_seconds: null,
    sources: {},
    overrides: {},
    preset: null,
    title: `Test ${id}`,
    description: "",
    actions: [],
    created_at: "2026-01-01T12:00:00Z",
    finished_at: null,
  };
}

describe("listAllActiveTests", () => {
  it("reads every active page past the API's 200-item limit", async () => {
    const all = Array.from({ length: 450 }, (_, n) => makeTest(n + 1));
    const fetchMock = vi.fn<typeof fetch>(async (input) =>
      pagedResponse(new URL(String(input), "http://plyforge.test"), all),
    );
    vi.stubGlobal("fetch", fetchMock);

    const page = await listAllActiveTests();

    expect(page.items.map((t) => t.id)).toEqual(all.map((t) => t.id));
    expect(page.total).toBe(450);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("deduplicates a test that shifts across an offset boundary mid-read", async () => {
    const first = Array.from({ length: 200 }, (_, n) => makeTest(n + 1));
    // Test 200 appears again at the start of the second page.
    const second = [makeTest(200), makeTest(201)];
    let calls = 0;
    const fetchMock = vi.fn<typeof fetch>(async () => {
      calls += 1;
      return Response.json({
        items: calls === 1 ? first : second,
        total: 202,
        limit: 200,
        offset: calls === 1 ? 0 : 200,
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const page = await listAllActiveTests();

    expect(page.items.length).toBe(201);
    expect(page.total).toBe(201);
  });
});
