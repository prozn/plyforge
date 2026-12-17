import { describe, expect, it } from "vitest";
import { significance } from "./significance";

describe("significance", () => {
  it.each([
    [{ low: 0.5, high: 9 }, "positive"],
    [{ low: -9, high: -0.5 }, "negative"],
    [{ low: -3, high: 4 }, "neutral"],
    [{ low: 0, high: 4 }, "neutral"],
    [{ low: -4, high: 0 }, "neutral"],
    [undefined, "neutral"],
  ] as const)("calls %o %s", (interval, expected) => {
    expect(significance(interval)).toBe(expected);
  });
});
