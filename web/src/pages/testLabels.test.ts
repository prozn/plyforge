import { describe, expect, it } from "vitest";
import { formatDuration, gamesLabel } from "./testLabels";

describe("formatDuration", () => {
  it.each([
    [null, "–"],
    [20, "<1m"],
    [45 * 60, "45m"],
    [3 * 3600 + 20 * 60 + 29, "3h 20m"],
    [2 * 86400 + 4 * 3600 + 50 * 60, "2d 4h"],
    [12 * 3600, "12h 0m"],
  ])("shows %s seconds as %s", (seconds, label) => {
    expect(formatDuration(seconds)).toBe(label);
  });
});

describe("gamesLabel", () => {
  it("counts the games out of the test's total", () => {
    expect(gamesLabel({ results: { games: 1234 }, games: 20000 })).toBe("1,234 of 20,000");
  });

  it("counts only the games played when an SPRT has no maximum", () => {
    expect(gamesLabel({ results: { games: 56789 }, games: null })).toBe("56,789");
  });
});
