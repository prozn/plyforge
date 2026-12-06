import { describe, expect, it } from "vitest";
import { orphanedLabel, sizeLabel } from "./fileLabels";

describe("sizeLabel", () => {
  it("gives bytes in binary units, as the size caps count them", () => {
    expect(sizeLabel(193)).toBe("193 B");
    expect(sizeLabel(1536)).toBe("1.5 KB");
    expect(sizeLabel(12 * 1024 * 1024)).toBe("12 MB");
    expect(sizeLabel(3.25 * 1024 ** 3)).toBe("3.3 GB");
  });
});

describe("orphanedLabel", () => {
  it("counts the orphaned files and their size, or says nothing when there are none", () => {
    expect(orphanedLabel({ bytes: 0, orphaned_files: 0, orphaned_bytes: 0 })).toBeNull();
    expect(orphanedLabel({ bytes: 9, orphaned_files: 1, orphaned_bytes: 1536 })).toBe(
      "1 orphaned file, 1.5 KB",
    );
    expect(orphanedLabel({ bytes: 0, orphaned_files: 1200, orphaned_bytes: 2048 })).toBe(
      "1,200 orphaned files, 2 KB",
    );
  });
});
