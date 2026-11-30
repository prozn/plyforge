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

/** The games played, out of the test's total when it has one. */
export function gamesLabel(test: {
  results: Pick<Test["results"], "games">;
  games: number | null;
}) {
  const played = count(test.results.games);
  return test.games === null ? played : `${played} of ${count(test.games)}`;
}
