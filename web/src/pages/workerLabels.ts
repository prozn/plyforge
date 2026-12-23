import type {
  Block,
  LiveBatch,
  TestWorker,
  WorkerCoreClass,
  WorkerDisabled,
  WorkerProblem,
  WorkerTest,
} from "@/api/generated/model";
import { count, share } from "@/lib/format";
import { type Comparison, comparisonOf } from "./dashboardLabels";

const SIDES = { dev: "Dev", base: "Base" };

/** A worker's status cell: playing or idle, or why it is Blocked from the test. */
export function workerStatusLabel(worker: TestWorker): string {
  const block = worker.block;
  if (!block) return worker.status === "playing" ? "Playing" : "Idle";
  return blockLabel(block);
}

/** Why a worker is Blocked from a test, such as `Blocked: Dev build failed: …`. */
export function blockLabel(block: Block): string {
  if (block.reason === "too_slow") {
    return `Too slow: NPS factor ${(block.nps_factor ?? 0).toFixed(2)}`;
  }
  if (block.reason === "time_losses") {
    const forfeits = block.time_forfeits ?? 0;
    const games = block.games ?? 0;
    return `Blocked: ${count(forfeits)} time forfeits in ${count(games)} games (${share(forfeits, games) ?? "–"})`;
  }
  if (block.reason === "file_failed") {
    return `Blocked: file ${(block.file ?? "").slice(0, 12)} failed: ${block.detail ?? ""}`;
  }
  const side = block.side ? SIDES[block.side] : "";
  if (block.reason === "bench_failed")
    return `Blocked: ${side} bench failed: ${block.detail ?? ""}`;
  if (block.reason === "build_failed")
    return `Blocked: ${side} build failed: ${block.detail ?? ""}`;
  const reported = block.reported ?? [];
  const distinct = [...new Set(reported)];
  if (block.expected === null || distinct.length > 1) {
    return `Blocked: ${side} bench ${reported.map(count).join(", ")} differs between slots`;
  }
  return `Blocked: ${side} bench ${distinct.map(count).join(", ")}, expected ${count(block.expected)}`;
}

/** Who disabled a worker and why: `Disabled by ada: flaky RAM`. */
export function disabledLabel(disabled: WorkerDisabled): string {
  return `Disabled by ${disabled.by}: ${disabled.reason}`;
}

/** Short names of the Core classes the worker probes name, as in `8P+16E`. */
const CLASS_SHORT_NAMES: Record<string, string> = {
  "P-cores": "P",
  "E-cores": "E",
  "LP E-cores": "LPE",
  Performance: "P",
  Efficiency: "E",
  Super: "S",
};
/** Short names by speed, fastest first, for classes named otherwise. */
const BY_SPEED = ["P", "E", "LPE"];

/**
 * The cores a worker plays on out of its machine's, such as `16 of 16 cores` or, with
 * more than one Core class, `8 of 8P+16E cores`. Null from a worker too old to say.
 */
export function coreUseLabel(classes: WorkerCoreClass[]): string | null {
  if (classes.length === 0) return null;
  const inUse = classes.reduce((sum, c) => sum + c.in_use, 0);
  const [only] = classes;
  if (only && classes.length === 1) return `${inUse} of ${only.cores} cores`;
  const known = classes.every((c) => c.name in CLASS_SHORT_NAMES);
  const parts = classes.map(
    (c, i) => `${c.cores}${known ? CLASS_SHORT_NAMES[c.name] : (BY_SPEED[i] ?? `C${i}`)}`,
  );
  return `${inUse} of ${parts.join("+")} cores`;
}

const PROBLEM_LABELS: Record<Exclude<WorkerProblem, "blocked">, string> = {
  out_of_date: "Out of date",
  needs_upgrade: "Needs upgrade",
  mixed_core_classes: "Mixed core types",
  topology_unknown: "Topology unknown",
  uneven_speed: "Uneven speed",
  too_slow: "Too slow",
};

/** What a problem badge says: `Blocked ×n`, counting the tests, or the problem's name. */
export function problemLabel(problem: WorkerProblem, blockCount: number): string {
  return problem === "blocked" ? `Blocked ×${blockCount}` : PROBLEM_LABELS[problem];
}

/** Problems that keep a worker from playing at all: their badges show in red. */
export const SEVERE_PROBLEMS: ReadonlySet<WorkerProblem> = new Set<WorkerProblem>([
  "blocked",
  "needs_upgrade",
]);

/** What each problem badge means, for its tooltip. */
export const PROBLEM_HINTS: Record<WorkerProblem, string> = {
  out_of_date:
    "On another version than the instance's; it gets work while the instance accepts its protocol. With auto-update on, it relaunches as the instance's version once its Batches are done",
  needs_upgrade:
    "Its protocol version is no longer accepted, so it gets no work until it is upgraded",
  blocked: "Blocked from tests until it restarts or someone retries",
  mixed_core_classes: "Plays on more than one Core class, so its games run at different speeds",
  topology_unknown:
    "Can't tell its Core classes or SMT siblings, or can't pin games to CPUs (macOS)",
  uneven_speed: "Some of its slots bench much slower than its fastest; its page marks them",
  too_slow: "Over the instance's slow-worker limit for the tests it last benched",
};

/** Nodes per second, shortened: `1.72M`, `302k` or `950`. */
export function npsLabel(nps: number): string {
  if (nps >= 1e6) return `${(nps / 1e6).toFixed(2)}M`;
  if (nps >= 1e3) return `${Math.round(nps / 1e3)}k`;
  return String(Math.round(nps));
}

/** CPU numbers in the order given, ascending runs joined as ranges: `0,2,4-6,12`. */
export function cpuListLabel(cpus: number[]): string {
  const parts: string[] = [];
  let start = 0;
  cpus.forEach((cpu, i) => {
    const next = cpus[i + 1];
    if (next === cpu + 1) return;
    const first = cpus[start];
    parts.push(first === cpu ? String(cpu) : `${first}-${cpu}`);
    start = i + 1;
  });
  return parts.join(",");
}

/** How many Batches a worker plays at once, such as `8 batches`; null unless several. */
export function liveBatchesLabel(batches: number): string | null {
  return batches > 1 ? `${count(batches)} batches` : null;
}

/** A Lane's game slots and what they run on: `1 slot · CPU 3`, or the CPU threads it
 * takes where the worker can't pin. */
export function laneLabel(lane: Pick<LiveBatch, "slots" | "threads" | "cpu_list">): string {
  const slots = lane.slots === 1 ? "1 slot" : `${count(lane.slots)} slots`;
  if (lane.cpu_list === null) {
    return `${slots} · ${lane.threads === 1 ? "1 thread" : `${count(lane.threads)} threads`}`;
  }
  return `${slots} · ${lane.cpu_list.length === 1 ? "CPU" : "CPUs"} ${cpuListLabel(lane.cpu_list)}`;
}

/** How long a lease has left, such as `4 min left`, rounded up. */
export function leaseLabel(expiresAt: string, now: number = Date.now()): string {
  const seconds = Math.ceil((new Date(expiresAt).getTime() - now) / 1000);
  if (seconds <= 0) return "ran out";
  return seconds < 60 ? `${seconds}s left` : `${Math.ceil(seconds / 60)} min left`;
}

/** What a test a worker played compares, as the dashboard and user page show it. */
export function workerComparison(test: WorkerTest): Comparison {
  return comparisonOf({
    type: test.type,
    title: test.title,
    devRef: test.dev_ref,
    baseRef: test.base_ref,
    spsaParameters: test.spsa_parameters ?? 0,
  });
}
