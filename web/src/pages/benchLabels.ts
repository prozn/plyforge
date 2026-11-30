import type { TestWorker } from "@/api/generated/plyforge";

const count = (n: number) => n.toLocaleString("en-US");

/**
 * The note under a side's Bench field: where the expected bench comes from, given what
 * was typed and the commit's `Bench:` line (null when it has none, undefined while it
 * isn't known yet). A warning when the two differ, or when there is neither.
 */
export function benchNote(
  typed: string,
  commit: number | null | undefined,
): { text: string; warning: boolean } | null {
  if (commit === undefined) return null;
  const given = typed.trim();
  if (commit === null) {
    return given
      ? { text: "The commit has no Bench: line.", warning: false }
      : { text: "The commit has no Bench: line. Type its bench.", warning: true };
  }
  if (!given) return { text: `From the commit: Bench ${count(commit)}.`, warning: false };
  if (Number(given) === commit) return { text: "Matches the commit.", warning: false };
  return {
    text: `The commit says Bench ${count(commit)}. The bench typed here wins.`,
    warning: true,
  };
}

const SIDES = { dev: "Dev", base: "Base" };

/** A worker's status cell: playing or idle, or why it is Blocked from the test. */
export function workerStatusLabel(worker: TestWorker): string {
  const block = worker.block;
  if (!block) return worker.status === "playing" ? "Playing" : "Idle";
  if (block.reason === "too_slow") {
    return `Too slow: NPS factor ${(block.nps_factor ?? 0).toFixed(2)}`;
  }
  const side = block.side ? SIDES[block.side] : "";
  const reported = block.reported ?? [];
  const distinct = [...new Set(reported)];
  if (block.expected === null || distinct.length > 1) {
    return `Blocked: ${side} bench ${reported.map(count).join(", ")} differs between slots`;
  }
  return `Blocked: ${side} bench ${distinct.map(count).join(", ")}, expected ${count(block.expected)}`;
}
