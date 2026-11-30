import type { TestWorker } from "@/api/generated/plyforge";

const count = (n: number) => n.toLocaleString("en-US");

const SIDES = { dev: "Dev", base: "Base" };

/** A worker's status cell: playing or idle, or why it is Blocked from the test. */
export function workerStatusLabel(worker: TestWorker): string {
  const block = worker.block;
  if (!block) return worker.status === "playing" ? "Playing" : "Idle";
  if (block.reason === "too_slow") {
    return `Too slow: NPS factor ${(block.nps_factor ?? 0).toFixed(2)}`;
  }
  if (block.reason === "time_losses") {
    const forfeits = block.time_forfeits ?? 0;
    const games = block.games ?? 0;
    const share = games === 0 ? 0 : (100 * forfeits) / games;
    return `Blocked: ${count(forfeits)} time losses in ${count(games)} games (${share.toFixed(1)}%)`;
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
