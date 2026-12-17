import { describe, expect, it } from "vitest";
import type { InstanceStorage } from "@/api/generated/model";
import {
  allOrphans,
  diskShares,
  isLowOnSpace,
  mbEquivalent,
  plyforgeBytes,
  tightensRetention,
} from "./storageLabels";

const GB = 1024 ** 3;

function storage(disk: { total: number; free: number }): InstanceStorage {
  return {
    books: { bytes: 1 * GB, orphaned_files: 2, orphaned_bytes: 100 },
    networks: { bytes: 2 * GB, orphaned_files: 0, orphaned_bytes: 0 },
    pgns: { bytes: 3 * GB, orphaned_files: 1, orphaned_bytes: 50 },
    disk: { total_bytes: disk.total, free_bytes: disk.free },
  };
}

describe("diskShares", () => {
  it("splits the used space into each kind of file and everything else", () => {
    const shares = diskShares(storage({ total: 100 * GB, free: 60 * GB }));
    expect(shares.map(({ part, bytes }) => [part, bytes / GB])).toEqual([
      ["books", 1],
      ["networks", 2],
      ["pgns", 3],
      ["other", 34],
    ]);
  });

  it("never counts less than nothing for everything else", () => {
    const shares = diskShares(storage({ total: 10 * GB, free: 5 * GB }));
    expect(shares.at(-1)?.bytes).toBe(0);
  });
});

describe("plyforgeBytes and allOrphans", () => {
  it("add up every kind of file", () => {
    const stored = storage({ total: 100 * GB, free: 60 * GB });
    expect(plyforgeBytes(stored)).toBe(6 * GB);
    expect(allOrphans(stored)).toEqual({ bytes: 0, orphaned_files: 3, orphaned_bytes: 150 });
  });
});

describe("isLowOnSpace", () => {
  it("is low under a tenth of the disk free", () => {
    expect(isLowOnSpace({ total_bytes: 100, free_bytes: 9 })).toBe(true);
    expect(isLowOnSpace({ total_bytes: 100, free_bytes: 10 })).toBe(false);
    expect(isLowOnSpace({ total_bytes: 0, free_bytes: 0 })).toBe(false);
  });
});

describe("mbEquivalent", () => {
  it("shows a limit of a GB or more in GB, and nothing otherwise", () => {
    expect(mbEquivalent("51200")).toBe("= 50 GB");
    expect(mbEquivalent("1536")).toBe("= 1.5 GB");
    expect(mbEquivalent("512")).toBeNull();
    expect(mbEquivalent("")).toBeNull();
    expect(mbEquivalent("lots")).toBeNull();
  });
});

describe("tightensRetention", () => {
  const off = { pgn_retention_days: null, pgn_max_mb: null };

  it("is true when a limit is added or lowered", () => {
    expect(tightensRetention(off, { ...off, pgn_retention_days: 30 })).toBe(true);
    expect(tightensRetention(off, { ...off, pgn_max_mb: 100 })).toBe(true);
    const set = { pgn_retention_days: 30, pgn_max_mb: 100 };
    expect(tightensRetention(set, { ...set, pgn_retention_days: 29 })).toBe(true);
    expect(tightensRetention(set, { ...set, pgn_max_mb: 99 })).toBe(true);
  });

  it("is false when limits are kept, raised or removed", () => {
    const set = { pgn_retention_days: 30, pgn_max_mb: 100 };
    expect(tightensRetention(set, set)).toBe(false);
    expect(tightensRetention(set, { pgn_retention_days: 60, pgn_max_mb: 200 })).toBe(false);
    expect(tightensRetention(set, off)).toBe(false);
    expect(tightensRetention(off, off)).toBe(false);
  });
});
