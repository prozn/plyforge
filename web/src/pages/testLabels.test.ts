import { describe, expect, it } from "vitest";
import {
  controlActions,
  eloLabel,
  formatDuration,
  gamesLabel,
  showsProgress,
  stateLabel,
} from "./testLabels";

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
  it("counts the games and the test's total", () => {
    expect(gamesLabel({ results: { games: 19500 }, games: 25000 })).toEqual({
      played: "19,500",
      total: "of 25,000",
    });
  });

  it("has no total when an SPRT has no maximum", () => {
    expect(gamesLabel({ results: { games: 56789 }, games: null })).toEqual({
      played: "56,789",
      total: null,
    });
  });
});

describe("eloLabel", () => {
  const plain = {
    pairs: 6,
    elo: { value: 88.616, error: 118.566 },
    los: 0.945,
    nelo: { value: 160.449, error: 131.559 },
    sprt: null,
  };

  it("shows the plain Elo and its 95% half-width", () => {
    expect(eloLabel({ stats: plain })).toBe("+88.6 ± 118.6");
  });

  it("shows an SPRT's median-unbiased Elo with its interval, which need not be symmetric", () => {
    const sprt = {
      llr: 1.43,
      elo: -3.456,
      elo_low: -11.234,
      elo_high: 8.765,
      los: 0.31,
      eta: null,
    };

    expect(eloLabel({ stats: { ...plain, sprt } })).toBe("−3.5 [−11.2, +8.8]");
  });

  it("is a dash before the first pair", () => {
    expect(eloLabel({ stats: null })).toBe("–");
  });
});

describe("controlActions", () => {
  it.each([
    ["pending", ["pause", "edit", "finish", "cancel", "delete"]],
    ["running", ["pause", "edit", "finish", "cancel", "delete"]],
    ["paused", ["resume", "edit", "finish", "cancel", "delete"]],
    ["finished", ["delete"]],
    ["cancelled", ["delete"]],
  ] as const)("offers a %s test %j", (state, actions) => {
    expect(controlActions(state)).toEqual(actions);
  });
});

describe("stateLabel", () => {
  it.each([
    [{ state: "pending", verdict: null }, "Queued"],
    [{ state: "paused", verdict: null }, "Paused"],
    [{ state: "cancelled", verdict: null }, "Cancelled"],
    [{ state: "finished", verdict: null }, "Finished"],
    [{ state: "finished", verdict: "passed" }, "Passed"],
  ] as const)("labels %j %s", (test, label) => {
    expect(stateLabel(test)).toBe(label);
  });
});

describe("showsProgress", () => {
  it.each([
    ["pending", 0, false],
    ["pending", 40, true], // resumed: back in the queue, with games played
    ["running", 0, true],
    ["finished", 200, true],
  ] as const)("a %s test with %d games: %s", (state, games, shown) => {
    expect(showsProgress({ state, results: { games } })).toBe(shown);
  });
});
