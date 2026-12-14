// What the tests dashboard shows of each test, as text and the few states that colour it.
import type {
  InstanceTotals,
  SprtSettings,
  SprtStats,
  SpsaProgress,
  SpsaSettings,
  Test,
  TestResults,
} from "@/api/generated/model";
import { count, dayLabel } from "@/lib/format";
import { signed } from "./testLabels";

export type Significance = "positive" | "negative" | "neutral";

/**
 * Positive only when the whole 95% interval lies above zero, negative only when it
 * lies wholly below, and neutral otherwise: colour says whether a difference is
 * significant, never which way the estimate leans.
 */
export function significance(low: number, high: number): Significance {
  if (low > 0) return "positive";
  if (high < 0) return "negative";
  return "neutral";
}

/**
 * The Elo and its 95% interval: an SPRT's median-unbiased Elo with its interval,
 * which need not be symmetric, or the plain Elo ± its half-width. None for SPSA,
 * whose score between perturbations measures no strength, or before the first pair.
 */
export function eloSummary(
  test: Pick<Test, "type" | "stats">,
): { value: string; interval: string; significance: Significance } | null {
  const { stats } = test;
  if (test.type === "spsa" || !stats) return null;
  if (stats.sprt) {
    const { elo, elo_low, elo_high } = stats.sprt;
    return {
      value: signed(elo),
      interval: `[${signed(elo_low)}, ${signed(elo_high)}]`,
      significance: significance(elo_low, elo_high),
    };
  }
  const { value, error } = stats.elo;
  return {
    value: signed(value),
    interval: `± ${error.toFixed(1)}`,
    significance: significance(value - error, value + error),
  };
}

export type Comparison =
  | { kind: "titled"; title: string; dev: string; base: string }
  | { kind: "refs"; dev: string; base: string }
  | { kind: "spsa"; title: string; revision: string; tuning: string };

/**
 * What a test compares, for two lines: its title over Dev vs Base, or Dev's ref over
 * Base's. An SPSA test has one Tuned configuration and no Dev or Base, so it shows its
 * Revision and what it tunes.
 */
export function comparison(
  test: Pick<Test, "type" | "title" | "dev" | "base" | "spsa">,
): Comparison {
  if (test.type === "spsa") {
    const params = test.spsa?.parameters.length ?? 0;
    return {
      kind: "spsa",
      title: test.title,
      revision: test.dev.ref,
      tuning: `tuning ${params} ${params === 1 ? "param" : "params"}`,
    };
  }
  if (test.title) {
    return { kind: "titled", title: test.title, dev: test.dev.ref, base: test.base.ref };
  }
  return { kind: "refs", dev: test.dev.ref, base: test.base.ref };
}

export type Progress =
  | {
      kind: "count";
      done: string;
      total: string;
      unit: "games" | "iter";
      percent: string;
      fraction: number;
    }
  | {
      kind: "llr";
      llr: number;
      lower: number;
      upper: number;
      text: string;
      bounds: string;
      games: string;
    };

type ProgressOf = Pick<Test, "type" | "games"> & {
  results: Pick<TestResults, "games">;
  sprt: Pick<SprtSettings, "lower" | "upper"> | null;
  spsa: Pick<SpsaSettings, "iterations"> | null;
  spsa_progress: Pick<SpsaProgress, "iterations"> | null;
  stats: { sprt: Pick<SprtStats, "llr"> | null } | null;
};

/**
 * How far a test has come: an SPRT's LLR between its bounds, an SPSA test's iterations,
 * or a Fixed-games test's games, each against its total.
 */
export function progress(test: ProgressOf): Progress {
  if (test.sprt) {
    const { lower, upper } = test.sprt;
    const llr = test.stats?.sprt?.llr ?? 0;
    const symmetric = lower.toFixed(2) === (-upper).toFixed(2);
    return {
      kind: "llr",
      llr,
      lower,
      upper,
      text: llr.toFixed(2),
      bounds: symmetric ? `±${upper.toFixed(2)}` : `[${signedBound(lower)}, ${signedBound(upper)}]`,
      games: `${count(test.results.games)} games`,
    };
  }
  const [done, total, unit] =
    test.type === "spsa"
      ? [test.spsa_progress?.iterations ?? 0, test.spsa?.iterations ?? 0, "iter" as const]
      : [test.results.games, test.games ?? 0, "games" as const];
  const fraction = total === 0 ? 0 : Math.min(1, done / total);
  return {
    kind: "count",
    done: count(done),
    total: count(total),
    unit,
    percent: `${Math.floor(fraction * 100)}%`,
    fraction,
  };
}

function signedBound(value: number): string {
  const text = Math.abs(value).toFixed(2);
  return value < 0 ? `−${text}` : `+${text}`;
}

/** What a queued test plans to play: its games or iterations, or an SPRT until its Verdict. */
export function planned(
  test: Pick<Test, "type" | "games"> & { spsa: Pick<SpsaSettings, "iterations"> | null },
): string {
  if (test.type === "spsa") return `${count(test.spsa?.iterations ?? 0)} iterations`;
  // An SPRT's games, if set, cap it; it plays until its Verdict.
  if (test.type === "sprt" || test.games === null) return "until a Verdict";
  return `${count(test.games)} games`;
}

export type EndedKind = "passed" | "failed" | "finished" | "cancelled";

/**
 * How a test ended, in the glossary's terms: an SPRT's Verdict, Cancelled, or else
 * Finished, which covers Fixed-games and SPSA tests and SPRTs finished by hand.
 */
export function endedKind(test: Pick<Test, "state" | "verdict">): EndedKind {
  if (test.verdict) return test.verdict;
  return test.state === "cancelled" ? "cancelled" : "finished";
}

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

/** About how long ago `iso` was, such as `3h ago`; the day itself once it's a week old. */
export function relativeTime(iso: string, now: Date): string {
  const ago = now.getTime() - new Date(iso).getTime();
  if (ago < MINUTE_MS) return "just now";
  if (ago < HOUR_MS) return `${Math.floor(ago / MINUTE_MS)}m ago`;
  if (ago < DAY_MS) return `${Math.floor(ago / HOUR_MS)}h ago`;
  if (ago < 2 * DAY_MS) return "yesterday";
  if (ago < 7 * DAY_MS) return `${Math.floor(ago / DAY_MS)}d ago`;
  return dayLabel(iso);
}

type Tile = { value: string; context: string };

/**
 * The statistics strip: workers playing of those connected, the share of threads
 * busy, the games a minute and the tests running, each with a line of context. The
 * queued and paused counts come from the dashboard's own list of active tests.
 */
export function totalsTiles(
  totals: InstanceTotals,
  tests: { running: number; queued: number; paused: number },
): {
  workers: Tile & { of: string };
  threads: Tile & { of: string; utilisation: number | null };
  games: Tile;
  tests: Tile;
} {
  const idle = totals.workers_connected - totals.workers_playing;
  const utilisation =
    totals.threads_total === 0 ? null : totals.threads_busy / totals.threads_total;
  return {
    workers: {
      value: String(totals.workers_playing),
      of: `/ ${totals.workers_connected}`,
      context:
        totals.workers_connected === 0 ? "No workers connected" : `${idle} connected and idle`,
    },
    threads:
      utilisation === null
        ? { value: "0", of: "", context: "No active threads", utilisation }
        : {
            value: String(Math.round(utilisation * 100)),
            of: "%",
            context: `${count(totals.threads_busy)} / ${count(totals.threads_total)}`,
            utilisation,
          },
    games: {
      value: totals.games_per_minute.toFixed(1),
      // The instance adds up each playing worker's measured pace (ADR 0004); there is
      // no fixed averaging window.
      context: totals.games_per_minute > 0 ? "At the current pace" : "Currently idle",
    },
    tests: {
      value: String(tests.running),
      context: `${tests.queued} queued · ${tests.paused} paused`,
    },
  };
}
