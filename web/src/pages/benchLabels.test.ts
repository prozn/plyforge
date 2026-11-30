import { describe, expect, it } from "vitest";
import { benchNote } from "./benchLabels";

describe("benchNote", () => {
  it("says the commit's bench is used when none is typed", () => {
    expect(benchNote("", 1234567)).toEqual({
      text: "From the commit: Bench 1,234,567.",
      warning: false,
    });
  });

  it("warns when the typed bench differs from the commit's", () => {
    expect(benchNote("111", 1234567)).toEqual({
      text: "The commit says Bench 1,234,567. The bench typed here wins.",
      warning: true,
    });
  });

  it("is quiet when the typed bench matches", () => {
    expect(benchNote("1234567", 1234567)).toEqual({
      text: "Matches the commit.",
      warning: false,
    });
  });

  it("asks for a bench when the commit has none", () => {
    expect(benchNote("", null)).toEqual({
      text: "The commit has no Bench: line. Type its bench.",
      warning: true,
    });
    expect(benchNote("42", null)).toEqual({
      text: "The commit has no Bench: line.",
      warning: false,
    });
  });

  it("says nothing before the commit is known", () => {
    expect(benchNote("", undefined)).toBeNull();
  });
});
