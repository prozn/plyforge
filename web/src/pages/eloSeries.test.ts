import { describe, expect, it } from "vitest";
import type { ResultsPoint } from "@/api/generated/model";
import { eloSeries, eloTone } from "./eloSeries";

const AT = "2026-11-29T10:00:00Z";

describe("eloSeries", () => {
  it("plots a Fixed-games test's Elo ± its error", () => {
    const points: ResultsPoint[] = [
      { at: AT, pairs: 10, elo: { value: 5, error: 20 }, llr: null, sprt_elo: null },
      { at: AT, pairs: 20, elo: { value: 3, error: 12 }, llr: null, sprt_elo: null },
    ];

    expect(eloSeries(points)).toEqual({
      pairs: [10, 20],
      value: [5, 3],
      low: [-15, -9],
      high: [25, 15],
    });
  });

  it("plots an SPRT test's median-unbiased Elo and its interval", () => {
    const points: ResultsPoint[] = [
      {
        at: AT,
        pairs: 10,
        elo: { value: 5, error: 20 },
        llr: 0.4,
        sprt_elo: { value: 4.5, low: -11, high: 30 },
      },
    ];

    expect(eloSeries(points)).toEqual({
      pairs: [10],
      value: [4.5],
      low: [-11],
      high: [30],
    });
  });
});

describe("eloTone", () => {
  it.each([
    [{ low: 0.5, high: 9 }, "positive"],
    [{ low: -9, high: -0.5 }, "negative"],
    [{ low: -3, high: 4 }, "neutral"],
    [{ low: 0, high: 4 }, "neutral"],
    [undefined, "neutral"],
  ] as const)("calls %o %s", (interval, tone) => {
    expect(eloTone(interval)).toBe(tone);
  });
});
