import { describe, expect, it } from "vitest";
import { sizeLabel } from "./fileLabels";

describe("sizeLabel", () => {
  it("gives bytes in binary units, as the size caps count them", () => {
    expect(sizeLabel(193)).toBe("193 B");
    expect(sizeLabel(1536)).toBe("1.5 KB");
    expect(sizeLabel(12 * 1024 * 1024)).toBe("12 MB");
    expect(sizeLabel(3.25 * 1024 ** 3)).toBe("3.3 GB");
  });
});
