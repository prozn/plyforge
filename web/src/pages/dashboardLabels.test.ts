import { describe, expect, it } from "vitest";
import type { TestStats } from "@/api/generated/model";
import {
  comparison,
  comparisonText,
  eloSummary,
  endedKind,
  planned,
  progress,
  relativeTime,
  totalsTiles,
} from "./dashboardLabels";

function plain(value: number, error: number): TestStats {
  return { pairs: 6, elo: { value, error }, los: 0.5, nelo: { value, error }, sprt: null };
}

function sprt(elo: number, low: number, high: number): TestStats {
  return {
    ...plain(0, 1),
    sprt: { elo, elo_low: low, elo_high: high, llr: 0.4, los: 0.5, eta: null },
  };
}

describe("eloSummary", () => {
  it("is positive when a symmetric interval lies wholly above zero", () => {
    expect(eloSummary({ type: "fixed_games", stats: plain(6.2, 4.1) })).toEqual({
      value: "+6.2",
      interval: "± 4.1",
      significance: "positive",
    });
  });

  it("is negative when a symmetric interval lies wholly below zero", () => {
    expect(eloSummary({ type: "fixed_games", stats: plain(-6.2, 4.1) })?.significance).toBe(
      "negative",
    );
  });

  it("is neutral when the interval spans zero, whatever the sign", () => {
    expect(eloSummary({ type: "fixed_games", stats: plain(1.6, 5.4) })?.significance).toBe(
      "neutral",
    );
    expect(eloSummary({ type: "fixed_games", stats: plain(-1.6, 5.4) })?.significance).toBe(
      "neutral",
    );
  });

  it("is neutral when the interval only touches zero", () => {
    expect(eloSummary({ type: "fixed_games", stats: plain(4, 4) })?.significance).toBe("neutral");
    expect(eloSummary({ type: "sprt", stats: sprt(-1.2, -2.4, 0) })?.significance).toBe("neutral");
  });

  it("uses an SPRT's median-unbiased Elo and its asymmetric interval", () => {
    expect(eloSummary({ type: "sprt", stats: sprt(4.1, 1.6, 6.7) })).toEqual({
      value: "+4.1",
      interval: "[+1.6, +6.7]",
      significance: "positive",
    });
    expect(eloSummary({ type: "sprt", stats: sprt(-1.9, -4.3, -0.5) })).toEqual({
      value: "−1.9",
      interval: "[−4.3, −0.5]",
      significance: "negative",
    });
  });

  it("keeps a non-regression pass neutral", () => {
    expect(eloSummary({ type: "sprt", stats: sprt(0.3, -1.8, 2.4) })?.significance).toBe("neutral");
  });

  it("shows no Elo for SPSA, even with stats", () => {
    expect(eloSummary({ type: "spsa", stats: plain(30, 2) })).toBeNull();
  });

  it("shows no Elo before the first pair", () => {
    expect(eloSummary({ type: "fixed_games", stats: null })).toBeNull();
  });
});

describe("comparison", () => {
  const dev = { ref: "lmr-pv-tweak", sha: "a".repeat(40), bench: null, bench_typed: false };
  const base = { ref: "main", sha: "b".repeat(40), bench: null, bench_typed: false };

  it("leads with the title, then Dev vs Base", () => {
    expect(
      comparison({ type: "sprt", title: "Reduce LMR at PV nodes", dev, base, spsa: null }),
    ).toEqual({
      kind: "titled",
      title: "Reduce LMR at PV nodes",
      dev: "lmr-pv-tweak",
      base: "main",
    });
  });

  it("leads with Dev's ref when there is no title", () => {
    expect(comparison({ type: "fixed_games", title: "", dev, base, spsa: null })).toEqual({
      kind: "refs",
      dev: "lmr-pv-tweak",
      base: "main",
    });
  });

  it("shows an SPSA test's Revision and how many params it tunes, never vs", () => {
    const spsa = {
      a_offset: 0,
      a_ratio: 0.1,
      iterations: 100,
      pairs_per_perturbation: null,
      spsa_alpha: 0.602,
      spsa_gamma: 0.101,
      parameters: ["a", "b", "c"].map((name) => ({
        name,
        kind: "int" as const,
        start: 1,
        min: 0,
        max: 2,
        a: 0,
        c: 1,
        c_end: 1,
        r_end: 0.002,
      })),
    };
    expect(comparison({ type: "spsa", title: "Tune", dev, base: dev, spsa })).toEqual({
      kind: "spsa",
      title: "Tune",
      revision: "lmr-pv-tweak",
      tuning: "tuning 3 params",
    });
  });
});

const SPRT_SETTINGS = {
  elo0: 0,
  elo1: 5,
  alpha: 0.05,
  beta: 0.05,
  lower: -2.944,
  upper: 2.944,
  model: "normalized" as const,
};

describe("progress", () => {
  it("counts a Fixed-games test's games against its total", () => {
    expect(
      progress({
        type: "fixed_games",
        games: 20_000,
        results: { games: 5240 },
        sprt: null,
        spsa: null,
        spsa_progress: null,
        stats: null,
      }),
    ).toEqual({
      kind: "count",
      done: "5,240",
      total: "20,000",
      unit: "games",
      percent: "26%",
      fraction: 0.262,
    });
  });

  it("counts an SPSA test's iterations, not its games", () => {
    const shown = progress({
      type: "spsa",
      games: null,
      results: { games: 6840 },
      sprt: null,
      spsa: { iterations: 20_000 },
      spsa_progress: { iterations: 3420 },
      stats: null,
    });
    expect(shown).toMatchObject({
      kind: "count",
      done: "3,420",
      total: "20,000",
      unit: "iter",
      percent: "17%",
    });
  });

  it("puts an SPRT's LLR against its bounds", () => {
    expect(
      progress({
        type: "sprt",
        games: null,
        results: { games: 18_412 },
        sprt: SPRT_SETTINGS,
        spsa: null,
        spsa_progress: null,
        stats: { sprt: { llr: 1.837 } },
      }),
    ).toEqual({
      kind: "llr",
      llr: 1.837,
      lower: -2.944,
      upper: 2.944,
      text: "1.84",
      bounds: "±2.94",
      games: "18,412 games",
    });
  });

  it("shows both bounds when they differ, and an LLR of zero before any pair", () => {
    expect(
      progress({
        type: "sprt",
        games: null,
        results: { games: 0 },
        sprt: { ...SPRT_SETTINGS, lower: -2.251, upper: 2.89 },
        spsa: null,
        spsa_progress: null,
        stats: null,
      }),
    ).toMatchObject({ llr: 0, text: "0.00", bounds: "[−2.25, +2.89]", games: "0 games" });
  });
});

describe("planned", () => {
  it.each([
    [{ type: "fixed_games" as const, games: 10_000, spsa: null }, "10,000 games"],
    [{ type: "spsa" as const, games: null, spsa: { iterations: 48_000 } }, "48,000 iterations"],
    [{ type: "sprt" as const, games: null, spsa: null }, "until a Verdict"],
    // A cap on an SPRT is the most it may play, not what it plans to.
    [{ type: "sprt" as const, games: 40_000, spsa: null }, "until a Verdict"],
  ])("plans %j as %s", (test, label) => {
    expect(planned(test)).toBe(label);
  });
});

describe("endedKind", () => {
  it.each([
    [{ state: "finished" as const, verdict: "passed" as const }, "passed"],
    [{ state: "finished" as const, verdict: "failed" as const }, "failed"],
    [{ state: "finished" as const, verdict: null }, "finished"],
    [{ state: "cancelled" as const, verdict: null }, "cancelled"],
  ])("calls %j %s", (test, kind) => {
    expect(endedKind(test)).toBe(kind);
  });
});

describe("relativeTime", () => {
  const now = new Date("2026-12-14T12:00:00Z");
  it.each([
    ["2026-12-14T11:59:40Z", "just now"],
    ["2026-12-14T11:35:00Z", "25m ago"],
    ["2026-12-14T09:00:00Z", "3h ago"],
    ["2026-12-13T10:00:00Z", "yesterday"],
    ["2026-12-10T12:00:00Z", "4d ago"],
  ])("shows %s as %s", (iso, label) => {
    expect(relativeTime(iso, now)).toBe(label);
  });

  it("gives the day for anything a week old or more", () => {
    expect(relativeTime("2026-11-28T12:00:00Z", now)).toMatch(/28.*Nov.*2026|Nov.*28.*2026/);
  });
});

describe("totalsTiles", () => {
  const counts = { running: 4, queued: 3, paused: 2 };

  it("describes a busy instance", () => {
    expect(
      totalsTiles(
        {
          workers_playing: 9,
          workers_connected: 11,
          threads_busy: 88,
          threads_total: 104,
          games_per_minute: 412.64,
          tests_running: 4,
          webhooks_auto_disabled: null,
        },
        counts,
      ),
    ).toEqual({
      workers: { value: "9", of: "/ 11", context: "2 connected and idle" },
      threads: { value: "85", of: "%", context: "88 / 104", utilisation: 88 / 104 },
      games: { value: "412.6", context: "At the current pace" },
      tests: { value: "4", context: "3 queued · 2 paused" },
    });
  });

  it("describes an idle instance", () => {
    expect(
      totalsTiles(
        {
          workers_playing: 0,
          workers_connected: 0,
          threads_busy: 0,
          threads_total: 0,
          games_per_minute: 0,
          tests_running: 0,
          webhooks_auto_disabled: null,
        },
        { running: 0, queued: 0, paused: 0 },
      ),
    ).toEqual({
      workers: { value: "0", of: "/ 0", context: "No workers connected" },
      threads: { value: "0", of: "", context: "No active threads", utilisation: null },
      games: { value: "0.0", context: "Currently idle" },
      tests: { value: "0", context: "0 queued · 0 paused" },
    });
  });
});

describe("comparisonText", () => {
  it("puts a title before Dev vs Base", () => {
    expect(comparisonText({ kind: "titled", title: "LMR", dev: "patch", base: "main" })).toBe(
      "LMR: patch vs main",
    );
  });

  it("gives Dev vs Base alone without a title", () => {
    expect(comparisonText({ kind: "refs", dev: "patch", base: "main" })).toBe("patch vs main");
  });

  it("gives an SPSA test's Revision and tuning, after its title if it has one", () => {
    const spsa = { kind: "spsa", revision: "patch", tuning: "tuning 3 params" } as const;
    expect(comparisonText({ ...spsa, title: "Tune" })).toBe("Tune: patch, tuning 3 params");
    expect(comparisonText({ ...spsa, title: "" })).toBe("patch, tuning 3 params");
  });
});
