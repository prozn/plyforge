import type { Test } from "@/api/generated/model";
import { count, percent } from "@/lib/format";
import { formatDuration, VERDICT_LABELS } from "./testLabels";

function sideValues(dev: number | null, base: number | null): string {
  return dev === base ? String(dev ?? "default") : `${dev ?? "default"}/${base ?? "default"}`;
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

/** The test page's monospace stats block, one line per entry. */
export function statsLines(test: Test): string[] {
  const { results, stats } = test;
  const pairs = results.pentanomial.reduce((sum, count) => sum + count, 0);
  const lines = [
    `Games: ${results.games}${test.games === null ? "" : ` of ${test.games}`}  Pairs: ${pairs}  W: ${results.wins}  L: ${results.losses}  D: ${results.draws}`,
  ];
  if (test.spsa && test.spsa_progress) {
    lines.push(`Iterations: ${test.spsa_progress.iterations} of ${test.spsa.iterations}`);
  }
  lines.push(`Ptnml(0-2): [${results.pentanomial.join(", ")}]`);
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
    const pairs = count(Math.round(eta.remaining_pairs));
    return [`ETA: ${time} (${pairs} pairs)  Pass chance: ${percent(eta.pass_probability)}`];
  }
  return test.state === "finished" ? [] : [`ETA: ${time}`];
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
  const threads = sideValues(test.dev_threads, test.base_threads);
  const hash = sideValues(test.dev_hash, test.base_hash);
  lines.push(`TC: ${test.tc} Threads: ${threads} Hash: ${hash}`, url);
  return lines.join("\n");
}
