import type { Test } from "@/api/generated/plyforge";

// Tests don't set Threads or Hash yet: each game gets one thread and the engine's own
// Hash default. Per-side UCI options replace these when they land.
const THREADS = 1;
const HASH = "default";

function percent(fraction: number): string {
  return `${(fraction * 100).toFixed(1)}%`;
}

/** The test page's monospace stats block, one line per entry. */
export function statsLines(test: Test): string[] {
  const { results, stats } = test;
  const pairs = results.pentanomial.reduce((sum, count) => sum + count, 0);
  const lines = [
    `Games: ${results.games} of ${test.games}  Pairs: ${pairs}  W: ${results.wins}  L: ${results.losses}  D: ${results.draws}`,
    `Ptnml(0-2): [${results.pentanomial.join(", ")}]`,
  ];
  if (stats) {
    lines.push(
      `Elo: ${stats.elo.value.toFixed(2)} ± ${stats.elo.error.toFixed(2)} (95%)  LOS: ${percent(stats.los)}`,
      `nElo: ${stats.nelo.value.toFixed(2)} ± ${stats.nelo.error.toFixed(2)} (95%)`,
    );
  }
  return lines;
}

/** The plain-text summary the Copy button puts on the clipboard, laid out as Fishtest's. */
export function copySummary(test: Test, url: string): string {
  const { results, stats } = test;
  const lines = [
    `Total: ${results.games} W: ${results.wins} L: ${results.losses} D: ${results.draws}`,
    `Ptnml(0-2): ${results.pentanomial.join(", ")}`,
  ];
  if (stats) {
    lines.unshift(
      `Elo: ${stats.elo.value.toFixed(2)} ± ${stats.elo.error.toFixed(1)} (95%) LOS: ${percent(stats.los)}`,
    );
    lines.push(`nElo: ${stats.nelo.value.toFixed(2)} ± ${stats.nelo.error.toFixed(1)} (95%)`);
  }
  lines.push(`TC: ${test.tc} Threads: ${THREADS} Hash: ${HASH}`, url);
  return lines.join("\n");
}
