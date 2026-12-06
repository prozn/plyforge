import { describe, expect, it } from "vitest";
import type { NetworkTestUse } from "@/api/generated/model";
import { blockedReason, sidesLabel } from "./networkLabels";

const test = (id: number): NetworkTestUse => ({ id, title: "", state: "running", sides: ["dev"] });
const FREE = { in_use_by: [], is_default: false, presets: [] };

describe("blockedReason", () => {
  it("is null for a Network nothing uses", () => {
    expect(blockedReason(FREE)).toBeNull();
  });

  it.each([
    [{ in_use_by: [test(1)] }, "Stop the test that uses it before deleting it."],
    [{ in_use_by: [test(1), test(2)] }, "Stop the 2 tests that use it before deleting it."],
    [{ is_default: true }, "Choose another default before deleting it."],
    [{ presets: ["Fast"] }, "Choose another Network in Preset Fast before deleting it."],
    [
      { presets: ["Fast", "Slow", "Wide"] },
      "Choose another Network in Presets Fast, Slow and Wide before deleting it.",
    ],
  ])("says what to change for %o", (use, reason) => {
    expect(blockedReason({ ...FREE, ...use })).toBe(reason);
  });
});

describe("blockedReason on an archived Engine", () => {
  it("counts only live tests, as its default and Presets start none", () => {
    const network = { in_use_by: [], is_default: true, presets: ["Fast"] };
    expect(blockedReason(network, { archived: true })).toBeNull();
    expect(blockedReason({ ...network, in_use_by: [test(1)] }, { archived: true })).toBe(
      "Stop the test that uses it before deleting it.",
    );
  });
});

describe("sidesLabel", () => {
  it.each([
    [["dev"], "Dev"],
    [["base"], "Base"],
    [["dev", "base"], "Dev and Base"],
  ] as const)("names %o as %s", (sides, label) => {
    expect(sidesLabel([...sides])).toBe(label);
  });
});
