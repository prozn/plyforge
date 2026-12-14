import { describe, expect, it } from "vitest";
import type { Test } from "@/api/generated/model";
import { copySummary, statsLines } from "./testSummary";

const finished: Test = {
  id: 42,
  type: "fixed_games",
  state: "finished",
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
  dev: { ref: "dev", sha: "a".repeat(40), bench: 7654321, bench_typed: false },
  base: { ref: "main", sha: "b".repeat(40), bench: 1234567, bench_typed: false },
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
  games: 12,
  sprt: null,
  spsa: null,
  spsa_progress: null,
  verdict: null,
  results: { games: 12, wins: 3, losses: 0, draws: 9, pentanomial: [0, 0, 4, 1, 1] },
  endings: {
    normal: 12,
    adjudication: 0,
    time_forfeit: 0,
    illegal_move: 0,
    disconnect: 0,
    stall: 0,
    interrupted: 0,
  },
  stats: {
    pairs: 6,
    elo: { value: 88.61601932493127, error: 118.5664468777145 },
    los: 0.9452032356943892,
    nelo: { value: 160.4491691049963, error: 131.55950915674046 },
    sprt: null,
  },
  llr_trend: null,
  elo_trend: null,
  workers: 0,
  build_failing: false,
  eta_seconds: null,
  sources: {},
  overrides: {},
  preset: null,
  title: "",
  description: "",
  actions: [],
  created_at: "2026-11-29T10:00:00Z",
  finished_at: "2026-11-29T10:05:00Z",
};

const sprtSettings = {
  elo0: 0,
  elo1: 2,
  model: "normalized",
  alpha: 0.05,
  beta: 0.05,
  lower: -2.9444389791664403,
  upper: 2.9444389791664403,
} as const satisfies Test["sprt"];

const running: Test = {
  ...finished,
  type: "sprt",
  state: "running",
  games: 20000,
  sprt: sprtSettings,
  finished_at: null,
  workers: 2,
  eta_seconds: 3 * 3600 + 20 * 60,
  stats: {
    pairs: 6,
    elo: { value: 88.61601932493127, error: 118.5664468777145 },
    los: 0.9452032356943892,
    nelo: { value: 160.4491691049963, error: 131.55950915674046 },
    sprt: {
      llr: 1.4321,
      elo: 3.456,
      elo_low: -1.234,
      elo_high: 8.765,
      los: 0.8123,
      eta: { pass_probability: 0.7345, remaining_pairs: 1234.4 },
    },
  },
};

const passed: Test = {
  ...running,
  state: "finished",
  verdict: "passed",
  finished_at: "2026-11-29T10:05:00Z",
  workers: 0,
  eta_seconds: null,
  stats: running.stats && {
    ...running.stats,
    sprt: running.stats.sprt && { ...running.stats.sprt, llr: 2.9567, eta: null },
  },
};

const spsaSettings = {
  iterations: 1000,
  spsa_alpha: 0.602,
  spsa_gamma: 0.101,
  a_ratio: 0.1,
  a_offset: 100,
  pairs_per_perturbation: null,
  parameters: [
    {
      name: "Aggression",
      kind: "int",
      start: 100,
      min: 0,
      max: 200,
      c_end: 10,
      r_end: 0.002,
      c: 20.09,
      a: 0.0,
    },
  ],
} as const satisfies Test["spsa"];

const tuning: Test = {
  ...finished,
  type: "spsa",
  state: "running",
  games: 2000,
  spsa: spsaSettings,
  spsa_progress: {
    iterations: 6,
    samples: 3,
    parameters: [{ name: "Aggression", value: 101.5, c: 16.2 }],
  },
  workers: 1,
  eta_seconds: 45 * 60,
  finished_at: null,
};

describe("statsLines", () => {
  it("shows games, pairs, the pentanomial, Elo and nElo", () => {
    expect(statsLines(finished)).toEqual([
      "Games: 12 of 12  Pairs: 6  W: 3  L: 0  D: 9",
      "Ptnml(0-2): [0, 0, 4, 1, 1]",
      "Elo: 88.62 ± 118.57 (95%)  LOS: 94.5%",
      "nElo: 160.45 ± 131.56 (95%)",
    ]);
  });

  it("adds an SPRT's LLR, median-unbiased Elo and ETA", () => {
    expect(statsLines(running)).toEqual([
      "Games: 12 of 20000  Pairs: 6  W: 3  L: 0  D: 9",
      "Ptnml(0-2): [0, 0, 4, 1, 1]",
      "LLR: 1.43 (-2.94, 2.94) [0.00, 2.00] nElo",
      "Elo: 3.46 [-1.23, 8.77] (95%, median-unbiased)  LOS: 81.2%",
      "nElo: 160.45 ± 131.56 (95%)",
      "ETA: 3h 20m (1,234 pairs)  Pass chance: 73.5%",
    ]);
  });

  it("has no time for an SPRT's ETA while no worker plays it", () => {
    expect(statsLines({ ...running, workers: 0, eta_seconds: null })).toContain(
      "ETA: – (1,234 pairs)  Pass chance: 73.5%",
    );
  });

  it("times a Fixed-games test's ETA, even before its first pair", () => {
    const starting: Test = {
      ...finished,
      state: "running",
      results: { games: 0, wins: 0, losses: 0, draws: 0, pentanomial: [0, 0, 0, 0, 0] },
      stats: null,
      workers: 1,
      eta_seconds: 45 * 60,
    };

    expect(statsLines(starting)).toContain("ETA: 45m");
  });

  it("shows an unknown ETA as a dash until the test finishes", () => {
    const waiting: Test = { ...finished, state: "pending", stats: null };

    expect(statsLines(waiting)).toContain("ETA: –");
    expect(statsLines(finished).some((line) => line.startsWith("ETA"))).toBe(false);
  });

  it("counts an SPRT's games without a maximum when it has none", () => {
    expect(statsLines({ ...running, games: null })[0]).toBe(
      "Games: 12  Pairs: 6  W: 3  L: 0  D: 9",
    );
  });

  it("drops the ETA once an SPRT has its verdict", () => {
    expect(statsLines(passed)).toContain("LLR: 2.96 (-2.94, 2.94) [0.00, 2.00] nElo");
    expect(statsLines(passed).some((line) => line.startsWith("ETA"))).toBe(false);
  });

  it("names logistic bounds Elo", () => {
    const logistic: Test = { ...running, sprt: { ...sprtSettings, model: "logistic" } };

    expect(statsLines(logistic)).toContain("LLR: 1.43 (-2.94, 2.94) [0.00, 2.00] Elo");
  });

  it("counts an SPSA test's completed Iterations against its budget", () => {
    expect(statsLines(tuning)).toEqual([
      "Games: 12 of 2000  Pairs: 6  W: 3  L: 0  D: 9",
      "Iterations: 6 of 1000",
      "Ptnml(0-2): [0, 0, 4, 1, 1]",
      "Elo: 88.62 ± 118.57 (95%)  LOS: 94.5%",
      "nElo: 160.45 ± 131.56 (95%)",
      "ETA: 45m",
    ]);
  });

  it("leaves out the statistics until a pair has finished", () => {
    const pending: Test = {
      ...finished,
      state: "pending",
      results: { games: 0, wins: 0, losses: 0, draws: 0, pentanomial: [0, 0, 0, 0, 0] },
      stats: null,
    };

    expect(statsLines(pending)).toEqual([
      "Games: 0 of 12  Pairs: 0  W: 0  L: 0  D: 0",
      "Ptnml(0-2): [0, 0, 0, 0, 0]",
      "ETA: –",
    ]);
  });
});

describe("copySummary", () => {
  it("shows shared Hash once and asymmetric values in Dev/Base order", () => {
    const test = { ...finished, dev_threads: 4, dev_hash: 64, base_hash: 64 };
    expect(copySummary(test, "url")).toContain("Threads: 4/1 Hash: 64");
    expect(copySummary({ ...test, base_hash: 128 }, "url")).toContain("Threads: 4/1 Hash: 64/128");
  });

  it("is the Fishtest-style plain-text block", () => {
    expect(copySummary(finished, "https://plyforge.example/tests/42")).toBe(
      [
        "Elo: 88.62 ± 118.6 (95%) LOS: 94.5%",
        "Total: 12 W: 3 L: 0 D: 9",
        "Ptnml(0-2): 0, 0, 4, 1, 1",
        "nElo: 160.45 ± 131.6 (95%)",
        "TC: 10+0.1 Threads: 1 Hash: default",
        "https://plyforge.example/tests/42",
      ].join("\n"),
    );
  });

  it("leads an SPRT's block with its verdict and LLR, as Fishtest does", () => {
    expect(copySummary(passed, "https://plyforge.example/tests/42")).toBe(
      [
        "Passed SPRT",
        "LLR: 2.96 (-2.94, 2.94) <0.00, 2.00> nElo",
        "Elo: 3.46 [-1.23, 8.77] (95%) LOS: 81.2%",
        "Total: 12 W: 3 L: 0 D: 9",
        "Ptnml(0-2): 0, 0, 4, 1, 1",
        "nElo: 160.45 ± 131.6 (95%)",
        "TC: 10+0.1 Threads: 1 Hash: default",
        "https://plyforge.example/tests/42",
      ].join("\n"),
    );
  });

  it("has only the totals before a pair has finished", () => {
    const pending: Test = {
      ...finished,
      results: { games: 1, wins: 1, losses: 0, draws: 0, pentanomial: [0, 0, 0, 0, 0] },
      stats: null,
    };

    expect(copySummary(pending, "https://plyforge.example/tests/42")).toBe(
      [
        "Total: 1 W: 1 L: 0 D: 0",
        "Ptnml(0-2): 0, 0, 0, 0, 0",
        "TC: 10+0.1 Threads: 1 Hash: default",
        "https://plyforge.example/tests/42",
      ].join("\n"),
    );
  });
});
