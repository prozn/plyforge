import type {
  DatagenAction,
  DatagenBlock,
  DatagenBlockReason,
  DatagenPauseReason,
  DatagenRun,
  User,
} from "@/api/generated/model";
import { count } from "@/lib/format";
import { shortHash, sizeLabel } from "./fileLabels";
import { mayControl, moderates, type Viewer } from "./testLabels";

/** Whether the viewer has the datagen permission, to create Datagen runs, resume them and
 * raise their targets: granted by an admin, or as an approver. */
export function mayGenerateData(viewer: Pick<User, "role" | "datagen_permission">): boolean {
  return viewer.datagen_permission || moderates(viewer);
}

const SCALES: Record<string, number> = { "": 1, k: 1e3, m: 1e6, b: 1e9 };

/**
 * A number of positions as typed, such as `500M`, `1.5B` or `2,000,000`; null for what
 * isn't a whole number of at least one.
 */
export function parsePositions(typed: string): number | null {
  const match = /^([\d,]+(?:\.\d+)?)\s*([kmb]?)$/i.exec(typed.trim());
  if (!match) return null;
  const [, digits = "", suffix = ""] = match;
  const scaled = Number(digits.replaceAll(",", "")) * (SCALES[suffix.toLowerCase()] ?? 1);
  const positions = Math.round(scaled);
  // Allows for what floating point leaves of a product such as 1.1 × 1,000,000.
  return positions >= 1 && Math.abs(scaled - positions) < 1e-3 ? positions : null;
}

/**
 * The actions the viewer may take from the run's page: those its state allows, which the
 * server lists, if they created it or are an approver. Unlike a test's, its author may edit
 * it whatever their role, but for its priority and throughput. Resuming it takes the
 * datagen permission too.
 */
export function datagenActions(
  run: Pick<DatagenRun, "author" | "actions">,
  viewer: Viewer & Pick<User, "datagen_permission">,
): DatagenAction[] {
  if (!mayControl(run, viewer)) return [];
  return mayGenerateData(viewer) ? run.actions : run.actions.filter((a) => a !== "resume");
}

/** The average positions a game has held so far, such as `136.8`; "–" before the first. */
export function positionsPerGame(run: Pick<DatagenRun, "positions" | "games">): string {
  return run.games === 0 ? "–" : (run.positions / run.games).toFixed(1);
}

/** The size of the run's Training data, such as `288 KB`, or that it was deleted. */
export function dataSizeLabel(run: Pick<DatagenRun, "data_bytes" | "data_deleted">): string {
  return run.data_deleted ? "Deleted" : sizeLabel(run.data_bytes);
}

/** The share of the target reached, rounded down so that only a run at its target, or
 * past it, shows `100%`. */
export function progressLabel(run: Pick<DatagenRun, "positions" | "target_positions">): string {
  if (run.positions >= run.target_positions) return "100%";
  return `${(Math.floor((run.positions / run.target_positions) * 1000) / 10).toFixed(1)}%`;
}

/** Why the instance paused a run by itself. */
export const PAUSE_REASON_LABELS: Record<DatagenPauseReason, string> = {
  training_data_cap: "Training data cap reached",
};

export function isPauseReason(value: unknown): value is DatagenPauseReason {
  return typeof value === "string" && Object.hasOwn(PAUSE_REASON_LABELS, value);
}

const FAILURES: Record<Exclude<DatagenBlockReason, "bench_mismatch" | "file_failed">, string> = {
  build_failed: "Build failed",
  bench_failed: "Bench failed",
  datagen_failed: "Datagen failed",
  chunk_invalid: "Failed the checks",
};

/** Why a worker is Blocked from a Datagen run, such as `Build failed: make exited with 2`. */
export function datagenBlockLabel(block: DatagenBlock): string {
  if (block.reason === "bench_mismatch") {
    const reported = block.reported ?? [];
    const distinct = [...new Set(reported)];
    if (block.expected === null || distinct.length > 1) {
      return `Bench ${reported.map(count).join(", ")} differs between threads`;
    }
    return `Bench ${distinct.map(count).join(", ")}, expected ${count(block.expected)}`;
  }
  const what =
    block.reason === "file_failed"
      ? `File ${shortHash(block.file ?? "")} failed`
      : FAILURES[block.reason];
  return block.detail === null ? what : `${what}: ${block.detail}`;
}
