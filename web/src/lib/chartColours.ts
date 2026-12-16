// The colours charts draw with. uPlot paints on a canvas, which can't read CSS
// variables, so they are read from the theme's tokens on the document root, and read
// again when the system colour scheme changes.
import { useEffect, useState } from "react";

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
  barFill: string;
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

/** `#rrggbb` as `rgba(…)` with `alpha`. */
export function withAlpha(hex: string, alpha: number): string {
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
    barFill: withAlpha(progress, 0.6),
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
