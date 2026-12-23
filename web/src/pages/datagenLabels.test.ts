import { describe, expect, it } from "vitest";
import type { DatagenBlock } from "@/api/generated/model";
import {
  datagenBlockLabel,
  parsePositions,
  positionsPerGame,
  progressLabel,
} from "./datagenLabels";

describe("parsePositions", () => {
  it.each([
    ["500M", 500_000_000],
    ["1.5b", 1_500_000_000],
    ["300 k", 300_000],
    ["2,000,000", 2_000_000],
    ["42", 42],
    // 1.1 * 1e6 isn't whole in floating point.
    ["1.1M", 1_100_000],
  ])("reads %s", (typed, positions) => {
    expect(parsePositions(typed)).toBe(positions);
  });

  it.each(["", "lots", "0", "-5M", "0.5", "5T", "1.2.3M"])("refuses %j", (typed) => {
    expect(parsePositions(typed)).toBeNull();
  });
});

describe("positionsPerGame", () => {
  it("averages over the games so far", () => {
    expect(positionsPerGame({ positions: 68_400, games: 500 })).toBe("136.8");
  });

  it("is unknown before the first game", () => {
    expect(positionsPerGame({ positions: 0, games: 0 })).toBe("–");
  });
});

describe("progressLabel", () => {
  it("is the share of the target reached", () => {
    expect(progressLabel({ positions: 68_400, target_positions: 1_000_000 })).toBe("6.8%");
  });

  it("doesn't round up to the target", () => {
    expect(progressLabel({ positions: 999_999, target_positions: 1_000_000 })).toBe("99.9%");
  });

  it("shows an overshoot as the target reached", () => {
    expect(progressLabel({ positions: 1_034_000, target_positions: 1_000_000 })).toBe("100%");
  });
});

describe("datagenBlockLabel", () => {
  const block: DatagenBlock = {
    worker_id: "0b7c9a52-5d0e-4c8e-9a43-0f1d2b3c4d5e",
    worker: "box",
    owner: "ada",
    reason: "datagen_failed",
    expected: null,
    reported: null,
    detail: "exited with 1",
    file: null,
    since: "2026-01-01T12:00:00Z",
  };

  it.each<[Partial<DatagenBlock>, string]>([
    [{}, "Datagen failed: exited with 1"],
    [{ reason: "build_failed", detail: "make exited with 2" }, "Build failed: make exited with 2"],
    [
      { reason: "chunk_invalid", detail: "Chunk 7: The file is empty." },
      "Failed the checks: Chunk 7: The file is empty.",
    ],
    // The Public view leaves the detail out.
    [{ reason: "bench_failed", detail: null }, "Bench failed"],
    [
      { reason: "file_failed", file: "c".repeat(64), detail: "not found" },
      "File cccccccccccc failed: not found",
    ],
    [{ reason: "bench_mismatch", expected: 1234, reported: [99, 99] }, "Bench 99, expected 1,234"],
    [
      { reason: "bench_mismatch", expected: 1234, reported: [1234, 99] },
      "Bench 1,234, 99 differs between threads",
    ],
  ])("says why: %j", (change, label) => {
    expect(datagenBlockLabel({ ...block, ...change })).toBe(label);
  });
});
