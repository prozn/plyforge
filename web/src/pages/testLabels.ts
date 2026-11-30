import type { Test } from "@/api/generated/plyforge";

const MINUTE = 60;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** About how long `seconds` is, to the minute or, past a day, the hour; "–" if unknown. */
export function formatDuration(seconds: number | null): string {
  if (seconds === null) return "–";
  if (seconds < MINUTE) return "<1m";
  if (seconds < HOUR) return `${Math.floor(seconds / MINUTE)}m`;
  if (seconds < DAY) {
    return `${Math.floor(seconds / HOUR)}h ${Math.floor((seconds % HOUR) / MINUTE)}m`;
  }
  return `${Math.floor(seconds / DAY)}d ${Math.floor((seconds % DAY) / HOUR)}h`;
}

const count = (n: number) => n.toLocaleString("en-US");

/** The games played, and "of" the test's total when it has one, for two lines. */
export function gamesLabel(test: {
  results: Pick<Test["results"], "games">;
  games: number | null;
}): { played: string; total: string | null } {
  return {
    played: count(test.results.games),
    total: test.games === null ? null : `of ${count(test.games)}`,
  };
}

/** A signed Elo to one decimal, with a true minus sign. */
function signed(value: number): string {
  const text = Math.abs(value).toFixed(1);
  return value < 0 && text !== "0.0" ? `−${text}` : `+${text}`;
}

/**
 * The plain Elo ± its 95% half-width, or an SPRT's median-unbiased Elo with its 95%
 * interval, which need not be symmetric; "–" before the first pair.
 */
export function eloLabel(test: Pick<Test, "stats">): string {
  const { stats } = test;
  if (!stats) return "–";
  if (stats.sprt) {
    const { elo, elo_low, elo_high } = stats.sprt;
    return `${signed(elo)} [${signed(elo_low)}, ${signed(elo_high)}]`;
  }
  return `${signed(stats.elo.value)} ± ${stats.elo.error.toFixed(1)}`;
}
