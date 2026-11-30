import { describe, expect, it } from "vitest";
import { count, percent, share } from "./format";

describe("format", () => {
  it("separates thousands", () => {
    expect(count(1234567)).toBe("1,234,567");
  });

  it("gives a percentage to one decimal", () => {
    expect(percent(0.9452)).toBe("94.5%");
    expect(share(3, 42)).toBe("7.1%");
  });

  it("gives no share of nothing", () => {
    expect(share(0, 0)).toBeNull();
  });
});
