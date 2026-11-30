import type { ResultsPoint } from "@/api/generated/plyforge";

/** The Elo chart's line and the edges of its 95% band, by pairs played. */
export interface EloSeries {
  pairs: number[];
  value: number[];
  low: number[];
  high: number[];
}

/**
 * What the Elo chart draws: an SPRT test's median-unbiased Elo and interval, the
 * figures its stats block shows, or otherwise the normal-approximation Elo ± error.
 */
export function eloSeries(points: ResultsPoint[]): EloSeries {
  const series: EloSeries = { pairs: [], value: [], low: [], high: [] };
  for (const point of points) {
    const { elo, sprt_elo: unbiased } = point;
    series.pairs.push(point.pairs);
    series.value.push(unbiased ? unbiased.value : elo.value);
    series.low.push(unbiased ? unbiased.low : elo.value - elo.error);
    series.high.push(unbiased ? unbiased.high : elo.value + elo.error);
  }
  return series;
}
