/** Whether an Elo interval shows Dev ahead, behind, or not yet either. */
export type Significance = "positive" | "negative" | "neutral";

/**
 * Positive only when the whole 95% interval lies above zero, negative only when it
 * lies wholly below, and neutral otherwise or with no interval yet: colour says whether
 * a difference is significant, never which way the estimate leans.
 */
export function significance(interval: { low: number; high: number } | undefined): Significance {
  if (!interval) return "neutral";
  if (interval.low > 0) return "positive";
  if (interval.high < 0) return "negative";
  return "neutral";
}
