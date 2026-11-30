import type { Test } from "@/api/generated/plyforge";
import { formatDuration } from "./testLabels";

// Tests don't set Threads or Hash yet, so engines play with their own defaults.
// Per-side UCI options replace these when they land.
const THREADS = "default";
const HASH = "default";

function percent(fraction: number): string {
  return `${(fraction * 100).toFixed(1)}%`;
}

type SprtSettings = NonNullable<Test["sprt"]>;
type SprtStats = NonNullable<NonNullable<Test["stats"]>["sprt"]>;

/** What an SPRT's Elo bounds are measured in. */
export function eloUnit(model: SprtSettings["model"]): string {
  return { normalized: "nElo", logistic: "Elo" }[model];
}

/** The LLR, its Wald bounds and the Elo bounds, with the Elo bounds in `brackets`. */
function llrLine(settings: SprtSettings, stats: SprtStats, brackets: [string, string]): string {
  const [open, close] = brackets;
  const wald = `(${settings.lower.toFixed(2)}, ${settings.upper.toFixed(2)})`;
  const elo = `${open}${settings.elo0.toFixed(2)}, ${settings.elo1.toFixed(2)}${close}`;
  return `LLR: ${stats.llr.toFixed(2)} ${wald} ${elo} ${eloUnit(settings.model)}`;
}

function unbiasedElo(stats: SprtStats): string {
  return `Elo: ${stats.elo.toFixed(2)} [${stats.elo_low.toFixed(2)}, ${stats.elo_high.toFixed(2)}]`;
}

export const VERDICT_LABELS: Record<NonNullable<Test["verdict"]>, string> = {
  passed: "Passed",
  failed: "Failed",
};

/** The test page's monospace stats block, one line per entry. */
export function statsLines(test: Test): string[] {
  const { results, stats } = test;
  const pairs = results.pentanomial.reduce((sum, count) => sum + count, 0);
  const lines = [
    `Games: ${results.games}${test.games === null ? "" : ` of ${test.games}`}  Pairs: ${pairs}  W: ${results.wins}  L: ${results.losses}  D: ${results.draws}`,
    `Ptnml(0-2): [${results.pentanomial.join(", ")}]`,
  ];
  if (!stats) return [...lines, ...etaLines(test)];
  const sprt = stats.sprt;
  if (test.sprt && sprt) {
    // An SPRT's plain Elo is biased by its stopping rule, so it shows Fishtest's
    // median-unbiased estimate instead.
    lines.push(
      llrLine(test.sprt, sprt, ["[", "]"]),
      `${unbiasedElo(sprt)} (95%, median-unbiased)  LOS: ${percent(sprt.los)}`,
    );
  } else {
    lines.push(
      `Elo: ${stats.elo.value.toFixed(2)} ± ${stats.elo.error.toFixed(2)} (95%)  LOS: ${percent(stats.los)}`,
    );
  }
  lines.push(`nElo: ${stats.nelo.value.toFixed(2)} ± ${stats.nelo.error.toFixed(2)} (95%)`);
  return [...lines, ...etaLines(test)];
}

/** How long the test has left, and for an SPRT the pairs that is and its pass chance. */
function etaLines(test: Test): string[] {
  const time = formatDuration(test.eta_seconds);
  const eta = test.stats?.sprt?.eta;
  if (eta) {
    const pairs = Math.round(eta.remaining_pairs).toLocaleString("en-US");
    return [`ETA: ${time} (${pairs} pairs)  Pass chance: ${percent(eta.pass_probability)}`];
  }
  return test.eta_seconds === null ? [] : [`ETA: ${time}`];
}

/** The plain-text summary the Copy button puts on the clipboard, laid out as Fishtest's. */
export function copySummary(test: Test, url: string): string {
  const { results, stats } = test;
  const lines = [
    `Total: ${results.games} W: ${results.wins} L: ${results.losses} D: ${results.draws}`,
    `Ptnml(0-2): ${results.pentanomial.join(", ")}`,
  ];
  const sprt = stats?.sprt;
  if (stats && test.sprt && sprt) {
    lines.unshift(
      llrLine(test.sprt, sprt, ["<", ">"]),
      `${unbiasedElo(sprt)} (95%) LOS: ${percent(sprt.los)}`,
    );
  } else if (stats) {
    lines.unshift(
      `Elo: ${stats.elo.value.toFixed(2)} ± ${stats.elo.error.toFixed(1)} (95%) LOS: ${percent(stats.los)}`,
    );
  }
  if (test.verdict) lines.unshift(`${VERDICT_LABELS[test.verdict]} SPRT`);
  if (stats) {
    lines.push(`nElo: ${stats.nelo.value.toFixed(2)} ± ${stats.nelo.error.toFixed(1)} (95%)`);
  }
  lines.push(`TC: ${test.tc} Threads: ${THREADS} Hash: ${HASH}`, url);
  return lines.join("\n");
}
