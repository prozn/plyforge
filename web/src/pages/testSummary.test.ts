import { describe, expect, it } from "vitest";
import type { Test } from "@/api/generated/plyforge";
import { copySummary, statsLines } from "./testSummary";

const finished: Test = {
  id: 42,
  type: "fixed_games",
  state: "finished",
  engine: "stub",
  author: "ada",
  dev: { ref: "dev", sha: "a".repeat(40) },
  base: { ref: "main", sha: "b".repeat(40) },
  tc: "10+0.1",
  games: 12,
  results: { games: 12, wins: 3, losses: 0, draws: 9, pentanomial: [0, 0, 4, 1, 1] },
  stats: {
    pairs: 6,
    elo: { value: 88.61601932493127, error: 118.5664468777145 },
    los: 0.9452032356943892,
    nelo: { value: 160.4491691049963, error: 131.55950915674046 },
  },
  created_at: "2026-11-29T10:00:00Z",
  finished_at: "2026-11-29T10:05:00Z",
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
    ]);
  });
});

describe("copySummary", () => {
  it("is the Fishtest-style plain-text block", () => {
    expect(copySummary(finished, "https://plyforge.example/tests/42")).toBe(
      [
        "Elo: 88.62 ± 118.6 (95%) LOS: 94.5%",
        "Total: 12 W: 3 L: 0 D: 9",
        "Ptnml(0-2): 0, 0, 4, 1, 1",
        "nElo: 160.45 ± 131.6 (95%)",
        "TC: 10+0.1 Threads: default Hash: default",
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
        "TC: 10+0.1 Threads: default Hash: default",
        "https://plyforge.example/tests/42",
      ].join("\n"),
    );
  });
});
