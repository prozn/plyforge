// The colours charts draw with. uPlot paints on a canvas, which can't read CSS
// variables, so they are read from the theme's tokens on the document root, and read
// again when the system colour scheme changes.
import { useEffect, useState } from "react";
import type { Significance } from "./significance";

export interface ChartColours {
  /** Axes, tick labels and reference lines. */
  axis: string;
  grid: string;
  /** The measured series, such as Elo or the LLR. */
  line: string;
  /** Its interval bounds. */
  lineSoft: string;
  /** The fill between those bounds. */
  band: string;
  /** Neutral data bars. */
  bar: string;
  pass: string;
  fail: string;
}

// Mid-tones that read on both themes, for when a token is unset.
const FALLBACK = {
  foreground: "#8a9099",
  muted: "#8a9099",
  subtle: "#8a9099",
  border: "#8a9099",
  positive: "#36b981",
  negative: "#e06464",
  progress: "#8a9099",
};

/** The colours of the Elo chart's line, its interval bounds and the band between. */
export type EloColours = Pick<ChartColours, "line" | "lineSoft" | "band">;

/**
 * The Elo chart's colours for its significance, as the dashboard's Elo trend colours it: green
 * once Dev is ahead, red once behind, and the neutral line until then.
 */
export function eloColours(colours: ChartColours, significance: Significance): EloColours {
  if (significance === "neutral") return colours;
  const hue = significance === "positive" ? colours.pass : colours.fail;
  return { line: hue, lineSoft: withAlpha(hue, 0.7), band: withAlpha(hue, 0.14) };
}

/**
 * One fill per pentanomial bucket, LL to WW: strong red, soft red, neutral, soft
 * green, strong green.
 */
export function pentanomialFills(colours: ChartColours): string[] {
  const strong = 0.85;
  const soft = 0.5;
  return [
    withAlpha(colours.fail, strong),
    withAlpha(colours.fail, soft),
    withAlpha(colours.bar, soft),
    withAlpha(colours.pass, soft),
    withAlpha(colours.pass, strong),
  ];
}

/** `#rrggbb` as `rgba(…)` with `alpha`. */
function withAlpha(hex: string, alpha: number): string {
  const value = Number.parseInt(hex.replace("#", ""), 16);
  return `rgba(${(value >> 16) & 255}, ${(value >> 8) & 255}, ${value & 255}, ${alpha})`;
}

const DARK = "(prefers-color-scheme: dark)";

function read(): ChartColours {
  const style = getComputedStyle(document.documentElement);
  const token = (name: string, fallback: string) => {
    const value = style.getPropertyValue(name).trim();
    return /^#[0-9a-f]{6}$/i.test(value) ? value : fallback;
  };
  const foreground = token("--foreground", FALLBACK.foreground);
  const muted = token("--muted-foreground", FALLBACK.muted);
  const border = token("--border", FALLBACK.border);
  const progress = token("--progress", FALLBACK.progress);
  return {
    axis: token("--subtle", FALLBACK.subtle),
    grid: withAlpha(border, 0.8),
    line: foreground,
    lineSoft: withAlpha(muted, 0.8),
    band: withAlpha(foreground, 0.08),
    bar: progress,
    pass: token("--positive", FALLBACK.positive),
    fail: token("--negative", FALLBACK.negative),
  };
}

/** The chart colours for the current colour scheme; a new object when it changes. */
export function useChartColours(): ChartColours {
  const [colours, setColours] = useState(read);
  useEffect(() => {
    const query = window.matchMedia(DARK);
    const onChange = () => setColours(read());
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  return colours;
}
