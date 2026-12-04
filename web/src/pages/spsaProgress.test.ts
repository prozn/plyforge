import { describe, expect, it } from "vitest";
import type { SpsaSample, Test } from "@/api/generated/model";
import { parameterRows, spsaSeries } from "./spsaProgress";

const spsa = {
  iterations: 1000,
  spsa_alpha: 0.602,
  spsa_gamma: 0.101,
  a_ratio: 0.1,
  a_offset: 100,
  pairs_per_perturbation: null,
  parameters: [
    {
      name: "Aggression",
      kind: "int",
      start: 100,
      min: 0,
      max: 200,
      c_end: 10,
      r_end: 0.002,
      c: 20,
      a: 0.5,
    },
    {
      name: "Scale",
      kind: "float",
      start: 1,
      min: 0.5,
      max: 1.5,
      c_end: 0.05,
      r_end: 0.002,
      c: 0.1,
      a: 0.001,
    },
  ],
} as const satisfies Test["spsa"];

function sample(iteration: number, values: number[]): SpsaSample {
  return { iteration, games: 2 * iteration, at: "2026-01-01T12:00:00Z", values };
}

describe("spsaSeries", () => {
  it("draws each parameter's distance from its start in units of its c, by Iteration", () => {
    const samples = [sample(4, [110, 0.95]), sample(12, [90, 1.2])];

    expect(spsaSeries(spsa, samples)).toEqual({
      iterations: [0, 4, 12],
      series: [
        { name: "Aggression", values: [0, 0.5, -0.5] },
        { name: "Scale", values: [0, expect.closeTo(-0.5), expect.closeTo(2)] },
      ],
    });
  });

  it("starts every line at zero before the first sample", () => {
    expect(spsaSeries(spsa, [])).toEqual({
      iterations: [0],
      series: [
        { name: "Aggression", values: [0] },
        { name: "Scale", values: [0] },
      ],
    });
  });
});

describe("parameterRows", () => {
  it("shows each parameter's start, current value, change, bounds and current c", () => {
    const progress = {
      iterations: 12,
      samples: 3,
      parameters: [
        { name: "Aggression", value: 101.53217, c: 0.5 },
        { name: "Scale", value: 0.987654321, c: 0.0912345 },
      ],
    };

    expect(parameterRows(spsa, progress)).toEqual([
      {
        name: "Aggression",
        start: "100",
        current: "101.532",
        delta: "+1.53217",
        min: "0",
        max: "200",
        c: "0.5",
      },
      {
        name: "Scale",
        start: "1",
        current: "0.987654",
        delta: "-0.0123457",
        min: "0.5",
        max: "1.5",
        c: "0.0912345",
      },
    ]);
  });

  it("shows no change as zero, unsigned", () => {
    const progress = {
      iterations: 0,
      samples: 0,
      parameters: [
        { name: "Aggression", value: 100, c: 20 },
        { name: "Scale", value: 1, c: 0.1 },
      ],
    };

    expect(parameterRows(spsa, progress).map((row) => row.delta)).toEqual(["0", "0"]);
  });
});
