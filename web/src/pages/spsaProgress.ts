// What the test page shows of an SPSA test's tuning: its normalised chart and its
// parameter table.
import type { SpsaProgress, SpsaSample, SpsaSettings } from "@/api/generated/model";

/** The normalised chart's lines, one per parameter, against Iterations played. */
export interface SpsaSeries {
  iterations: number[];
  series: { name: string; values: number[] }[];
}

/**
 * Each parameter's (value − start) / c at every sample, with c the constant fixed at
 * creation, so every line is in comparable units whatever γ is. The x-axis is the
 * Iterations each sample is stamped with, from 0 where every line starts.
 */
export function spsaSeries(spsa: SpsaSettings, samples: SpsaSample[]): SpsaSeries {
  return {
    iterations: [0, ...samples.map((sample) => sample.iteration)],
    series: spsa.parameters.map(({ name, start, c }, index) => ({
      name,
      values: [0, ...samples.map((sample) => ((sample.values[index] ?? start) - start) / c)],
    })),
  };
}

/** One row of the parameter table, formatted for display. */
export interface ParameterRow {
  name: string;
  start: string;
  current: string;
  delta: string;
  min: string;
  max: string;
  // The current c_k, at least 0.5 for an integer parameter.
  c: string;
}

/** A number to six significant figures, without exponent notation for everyday sizes. */
function sixFigures(value: number): string {
  return String(Number(value.toPrecision(6)));
}

function signed(value: number): string {
  const text = sixFigures(value);
  return value > 0 && text !== "0" ? `+${text}` : text;
}

/** Each parameter's start, current value, change, bounds and current c, in order. */
export function parameterRows(spsa: SpsaSettings, progress: SpsaProgress): ParameterRow[] {
  return spsa.parameters.map((parameter, index) => {
    const now = progress.parameters[index];
    const value = now?.value ?? parameter.start;
    return {
      name: parameter.name,
      start: sixFigures(parameter.start),
      current: sixFigures(value),
      delta: signed(value - parameter.start),
      min: sixFigures(parameter.min),
      max: sixFigures(parameter.max),
      c: now ? sixFigures(now.c) : "–",
    };
  });
}
