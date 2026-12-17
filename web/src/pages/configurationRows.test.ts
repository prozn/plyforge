import { describe, expect, it } from "vitest";
import type { Test } from "@/api/generated/model";
import { sideRows } from "./configurationRows";

const SPRT: Test = {
  actions: [],
  author: "ada",
  base: { ref: "main", sha: "b".repeat(40), bench: 100, bench_typed: false },
  base_engine: "stub",
  base_hash: 16,
  base_network: null,
  base_options: "",
  base_profile: "default",
  base_threads: 1,
  book: { sha256: "a".repeat(64), name: "UHO", format: "epd", variant: "standard", plies: null },
  build_failing: false,
  created_at: "2026-01-01T00:00:00Z",
  description: "",
  dev: { ref: "patch", sha: "c".repeat(40), bench: 200, bench_typed: false },
  dev_hash: 16,
  dev_network: null,
  dev_options: "",
  dev_profile: "fast",
  dev_threads: 1,
  draw: null,
  endings: {
    adjudication: 0,
    disconnect: 0,
    illegal_move: 0,
    interrupted: 0,
    normal: 0,
    stall: 0,
    time_forfeit: 0,
  },
  engine: "stub",
  eta_seconds: null,
  finished_at: null,
  games: null,
  id: 1,
  llr_trend: null,
  elo_trend: null,
  overrides: {},
  pgns: { games: 0, bytes: 0, deleted: false },
  preset: null,
  priority: 0,
  reference_nps: 1_000_000,
  resign: null,
  results: { games: 0, wins: 0, losses: 0, draws: 0, pentanomial: [0, 0, 0, 0, 0] },
  save_pgns: false,
  scale_method: "base",
  sources: {},
  sprt: {
    elo0: 0,
    elo1: 2,
    model: "normalized",
    alpha: 0.05,
    beta: 0.05,
    lower: -2.94,
    upper: 2.94,
  },
  spsa: null,
  spsa_progress: null,
  state: "pending",
  stats: null,
  syzygy: null,
  tc: "10+0.1",
  throughput: 100,
  title: "",
  type: "sprt",
  verdict: null,
  workers: 0,
};

/** Each row as [term, Dev's value, Base's value, whether they differ]. */
function table(test: Test) {
  return sideRows(test).map((row) => [row.term, row.dev?.value, row.base?.value, row.differs]);
}

describe("sideRows", () => {
  it("sets each of Dev's settings beside Base's and marks where they differ", () => {
    expect(table(SPRT)).toEqual([
      ["Revision", "patch (cccccccc)", "main (bbbbbbbb)", true],
      ["Bench", "200", "100", true],
      ["Build profile", "fast", "default", true],
      ["Threads", "1", "1", false],
      ["Hash", "16", "16", false],
      ["Extra UCI options", "None", "None", false],
    ]);
  });

  it("shows the Engines only when the sides play different ones", () => {
    const rows = table({ ...SPRT, base_engine: "other" });

    expect(rows[0]).toEqual(["Engine", "stub", "other", true]);
  });

  it("tells Revisions apart by commit, not by the name they were given", () => {
    const sameCommit = { ...SPRT, base: { ...SPRT.base, ref: "patch~0", sha: SPRT.dev.sha } };

    expect(sideRows(sameCommit)[0]).toMatchObject({ term: "Revision", differs: false });
  });

  it("marks Base's Revision with its source, as Base's is the one an author types", () => {
    const [revision] = sideRows(SPRT);

    expect(revision?.dev?.paths).toEqual([]);
    expect(revision?.base?.paths).toEqual(["base.ref"]);
  });

  it("gives an SPSA test its one Tuned configuration, with nothing to compare", () => {
    // Base's settings, whatever they hold, aren't played.
    const spsa: Test = { ...SPRT, type: "spsa", sprt: null };

    expect(table(spsa)).toEqual([
      ["Revision", "patch (cccccccc)", undefined, false],
      ["Bench", "200", undefined, false],
      ["Build profile", "fast", undefined, false],
      ["Threads", "1", undefined, false],
      ["Hash", "16", undefined, false],
      ["Extra UCI options", "None", undefined, false],
    ]);
  });
});
