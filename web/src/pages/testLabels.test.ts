import { describe, expect, it } from "vitest";
import type { Test } from "@/api/generated/model";
import {
  bookLabel,
  controlActions,
  formatDuration,
  mayRetry,
  networkLabel,
  pgnsLabel,
  showsProgress,
  signed,
  stateLabel,
  testTypeLabel,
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

describe("signed", () => {
  it.each([
    [3.21, 1, "+3.2"],
    [-3.21, 1, "−3.2"],
    [-0.01, 1, "+0.0"],
    [-2.25, 2, "−2.25"],
    [-0.001, 2, "+0.00"],
  ])("writes %d to %d decimals as %s, with no minus on zero", (value, decimals, text) => {
    expect(signed(value, decimals)).toBe(text);
  });
});

describe("controlActions", () => {
  const test: Pick<Test, "author" | "actions"> = {
    author: "bob",
    actions: ["pause", "edit", "delete"],
  };

  it.each([
    ["an approver", { username: "vic", role: "approver" }],
    ["an admin", { username: "ada", role: "admin" }],
  ] as const)("offers %s every action the state allows", (_, viewer) => {
    expect(controlActions(test, viewer)).toEqual(["pause", "edit", "delete"]);
  });

  it("offers a member author all but Edit, which changes only priority and throughput", () => {
    expect(controlActions(test, { username: "bob", role: "member" })).toEqual(["pause", "delete"]);
  });

  it("offers another member nothing", () => {
    expect(controlActions(test, { username: "carol", role: "member" })).toEqual([]);
  });
});

describe("mayRetry", () => {
  const test = { author: "bob" };

  it.each([
    ["the author", { username: "bob", role: "member" }, true],
    ["an Owner of the Engine", { username: "olga", role: "member" }, true],
    ["an approver", { username: "vic", role: "approver" }, true],
    ["another member", { username: "carol", role: "member" }, false],
  ] as const)("lets %s retry: %s", (_, viewer, allowed) => {
    expect(mayRetry(test, ["olga"], viewer)).toBe(allowed);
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

describe("a test's Book", () => {
  const sha256 = "a".repeat(64);

  it("says how its games open", () => {
    const epd = {
      sha256,
      name: "UHO 2024",
      format: "epd",
      variant: "standard",
      plies: null,
    } as const;
    expect(bookLabel(epd)).toBe("UHO 2024 (EPD)");
    expect(bookLabel({ ...epd, name: "Sicilians", format: "pgn", variant: "frc", plies: 8 })).toBe(
      "Sicilians (PGN, 8 plies, FRC)",
    );
    expect(bookLabel({ ...epd, format: "pgn" })).toBe("UHO 2024 (PGN, every move)");
    expect(bookLabel(null)).toBe("None");
  });
});

describe("networkLabel", () => {
  it("names a side's Network with the start of its hash", () => {
    expect(networkLabel({ name: "nn-1", sha256: "ab".repeat(32) })).toBe("nn-1 (abababababab)");
  });
});

describe("testTypeLabel", () => {
  it("names every test type, and shows a type it doesn't know as given", () => {
    expect(["fixed_games", "sprt", "spsa", "gauntlet"].map(testTypeLabel)).toEqual([
      "Fixed-games",
      "SPRT",
      "SPSA",
      "gauntlet",
    ]);
  });
});

describe("pgnsLabel", () => {
  it("offers the download with its games and size once there are games", () => {
    expect(pgnsLabel({ games: 1234, bytes: 5_767_168, deleted: false })).toEqual({
      summary: "PGNs (1,234 games, 5.5 MB)",
    });
    expect(pgnsLabel({ games: 2, bytes: 900, deleted: false })).toEqual({
      summary: "PGNs (2 games, 0.0 MB)",
    });
  });

  it("says when retention deleted them, and nothing before any game is in", () => {
    expect(pgnsLabel({ games: 0, bytes: 0, deleted: true })).toEqual({ note: "PGNs deleted" });
    expect(pgnsLabel({ games: 0, bytes: 0, deleted: false })).toBeNull();
  });
});
