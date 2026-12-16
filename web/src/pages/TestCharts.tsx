// The test page's charts. Both update in place as live events patch the caches.
import { useMemo, useRef } from "react";
import uPlot from "uplot";
import type { ResultsPoint, SpsaSample, SpsaSettings } from "@/api/generated/model";
import { type ChartColours, useChartColours, withAlpha } from "@/lib/chartColours";
import { type ChartOptions, useUPlot } from "@/lib/useUPlot";
import { eloSeries } from "./eloSeries";
import { spsaSeries } from "./spsaProgress";

export const PENTANOMIAL_LABELS = ["LL", "LD", "WL+DD", "WD", "WW"];

const FONT_FAMILY = '"Inter Variable", ui-sans-serif, system-ui, sans-serif';
const FONT = `12px ${FONT_FAMILY}`;
// One colour per SPSA parameter, repeating after ten. Mid-tones that read on both
// themes; a categorical palette needs its hues, so these aren't the theme's tokens.
const PALETTE = [
  "#0ea5e9",
  "#f97316",
  "#22c55e",
  "#a855f7",
  "#ef4444",
  "#eab308",
  "#14b8a6",
  "#ec4899",
  "#6366f1",
  "#84cc16",
];

// Tick steps for counts: 1, 2, 5, 10, 20, 50 and so on, never a fraction of a pair.
const WHOLE_STEPS = Array.from({ length: 8 }, (_, power) =>
  [1, 2, 5].map((step) => step * 10 ** power),
).flat();

function axisStyle(colours: ChartColours) {
  return {
    stroke: colours.axis,
    grid: { stroke: colours.grid },
    ticks: { stroke: colours.grid },
    font: FONT,
  };
}

/**
 * The options every line chart against a count shares: a cursor that reads values
 * without zooming, and a whole-number x-axis named `label` beside a plain y-axis.
 */
function byCount(
  label: string,
  colours: ChartColours,
): Pick<ChartOptions, "cursor" | "scales" | "axes"> {
  const axis = axisStyle(colours);
  return {
    cursor: { drag: { x: false, y: false } },
    scales: { x: { time: false } },
    axes: [
      { ...axis, label, labelFont: FONT, labelSize: 20, incrs: WHOLE_STEPS },
      { ...axis, size: 50 },
    ],
  };
}

/** Draws `text` at canvas position (x, y) in the chart's own font and colour. */
function label(u: uPlot, colour: string, text: string, x: number, y: number) {
  const ctx = u.ctx;
  ctx.save();
  ctx.fillStyle = colour;
  ctx.font = `${12 * devicePixelRatio}px ${FONT_FAMILY}`;
  ctx.textAlign = "center";
  ctx.fillText(text, x, y);
  ctx.restore();
}

/** Pairs by Dev's points, one bar per pentanomial bucket. */
export function PentanomialChart({
  pentanomial,
  diverging = false,
}: {
  pentanomial: number[];
  diverging?: boolean;
}) {
  const colours = useChartColours();
  const options = useMemo<ChartOptions>(() => {
    const bars = uPlot.paths.bars;
    const axis = axisStyle(colours);
    // PROTOTYPE: LL strong red … WW strong green.
    const neutral = colours.bar;
    const hues = [colours.fail, colours.fail, neutral, colours.pass, colours.pass];
    const fills = [0.85, 0.5, 0.5, 0.5, 0.85].map((alpha, i) =>
      withAlpha(hues[i] ?? neutral, alpha),
    );
    // No outline: each bar is its fill alone.
    const strokes = fills;
    const disp = diverging
      ? {
          fill: { unit: 3 as const, values: () => fills },
          stroke: { unit: 3 as const, values: () => strokes },
        }
      : undefined;
    return {
      height: 200,
      legend: { show: false },
      cursor: { show: false },
      scales: {
        x: { time: false, range: [-0.5, 4.5] },
        y: { range: (_u, _min, max) => [0, Math.max(1, max) * 1.15] },
      },
      axes: [
        {
          ...axis,
          grid: { show: false },
          splits: () => [0, 1, 2, 3, 4],
          values: (_u, splits) => splits.map((s) => PENTANOMIAL_LABELS[s] ?? ""),
        },
        { ...axis, size: 44, incrs: WHOLE_STEPS },
      ],
      series: [
        {},
        {
          label: "Pairs",
          stroke: colours.bar,
          fill: colours.barFill,
          paths: bars?.({ size: [0.6, 64], disp }),
          points: { show: false },
        },
      ],
      hooks: {
        // Each bar's count above it, since there's no cursor to read it from.
        draw: [
          (u) => {
            const [xs, counts] = u.data;
            xs.forEach((x, i) => {
              const count = counts?.[i];
              if (count == null) return;
              const left = u.valToPos(x, "x", true);
              const top = u.valToPos(count, "y", true) - 6 * devicePixelRatio;
              label(u, colours.axis, String(count), left, top);
            });
          },
        ],
      },
    };
  }, [colours, diverging]);
  const data = useMemo<uPlot.AlignedData>(() => [[0, 1, 2, 3, 4], pentanomial], [pentanomial]);
  const ref = useUPlot(options, data);
  return <div ref={ref} data-testid="pentanomial-chart" />;
}

function signed(value: number): string {
  return `${value >= 0 ? "+" : ""}${value.toFixed(1)}`;
}

/**
 * The hover box: pairs, the time the point was reported, and the Elo the chart draws
 * there, read from the chart's own series so it always matches the line.
 */
function tooltip(points: { current: ResultsPoint[] }): uPlot.Plugin {
  const box = document.createElement("div");
  box.className =
    "bg-card text-card-foreground pointer-events-none absolute z-10 rounded-md border px-2 py-1 text-xs whitespace-nowrap shadow-sm";
  box.hidden = true;
  return {
    hooks: {
      init: [(u) => u.over.append(box)],
      setCursor: [
        (u) => {
          const index = u.cursor.idx;
          const point = index == null ? undefined : points.current[index];
          if (index == null || !point || u.cursor.left == null || u.cursor.top == null) {
            box.hidden = true;
            return;
          }
          const [, values, lows, highs] = u.data;
          const [value, low, high] = [values?.[index], lows?.[index], highs?.[index]];
          if (value == null || low == null || high == null) {
            box.hidden = true;
            return;
          }
          box.hidden = false;
          const elo = `Elo ${signed(value)} [${signed(low)}, ${signed(high)}]`;
          box.textContent = `${point.pairs.toLocaleString()} pairs · ${new Date(point.at).toLocaleString()} · ${elo}`;
          const flip = u.cursor.left > u.over.clientWidth / 2;
          box.style.left = flip ? "" : `${u.cursor.left + 12}px`;
          box.style.right = flip ? `${u.over.clientWidth - u.cursor.left + 12}px` : "";
          box.style.top = `${u.cursor.top + 12}px`;
        },
      ],
    },
  };
}

/**
 * Marks the points only while there is just one: a line needs two, so the first
 * report would otherwise draw nothing.
 */
const lonePoint: uPlot.Series.Points.Show = (_u, _series, first, last) => first === last;

/**
 * Elo and its 95% interval against pairs played, from the test's history: the
 * median-unbiased estimate for an SPRT test, the normal approximation otherwise.
 */
export function EloChart({ points, toned = false }: { points: ResultsPoint[]; toned?: boolean }) {
  // The tooltip reads the latest points without drawing a new chart.
  const latest = useRef(points);
  latest.current = points;
  const base = useChartColours();
  // PROTOTYPE: the dashboard's rule, green once the 95% interval is above 0, red below.
  const last = eloSeries(points);
  const lo = last.low.at(-1);
  const hi = last.high.at(-1);
  const tone =
    !toned || lo == null || hi == null ? "neutral" : lo > 0 ? "pass" : hi < 0 ? "fail" : "neutral";
  const colours = useMemo<ChartColours>(() => {
    if (tone === "neutral") return base;
    const hue = base[tone];
    return { ...base, line: hue, lineSoft: withAlpha(hue, 0.7), band: withAlpha(hue, 0.14) };
  }, [base, tone]);
  const options = useMemo<ChartOptions>(
    () => ({
      height: 260,
      legend: { show: false },
      ...byCount("Pairs", colours),
      series: [
        {},
        { label: "Elo", stroke: colours.line, width: 2, points: { show: lonePoint, size: 8 } },
        { label: "95% low", stroke: colours.lineSoft, dash: [4, 4], points: { show: lonePoint } },
        { label: "95% high", stroke: colours.lineSoft, dash: [4, 4], points: { show: lonePoint } },
      ],
      bands: [{ series: [3, 2], fill: colours.band }],
      plugins: [tooltip(latest)],
      hooks: {
        draw: [
          // Elo 0, where Dev and Base are equal.
          (u) => {
            const y = u.valToPos(0, "y", true);
            if (y < u.bbox.top || y > u.bbox.top + u.bbox.height) return;
            const ctx = u.ctx;
            ctx.save();
            ctx.strokeStyle = colours.axis;
            ctx.setLineDash([6, 4]);
            ctx.beginPath();
            ctx.moveTo(u.bbox.left, y);
            ctx.lineTo(u.bbox.left + u.bbox.width, y);
            ctx.stroke();
            ctx.restore();
          },
          // A lone point has no band yet: join its 95% bounds with a whisker instead.
          (u) => {
            const [pairs, , low, high] = u.data;
            const [x, lo, hi] = [pairs[0], low?.[0], high?.[0]];
            if (pairs.length !== 1 || x == null || lo == null || hi == null) return;
            const left = u.valToPos(x, "x", true);
            const ctx = u.ctx;
            ctx.save();
            ctx.strokeStyle = colours.lineSoft;
            ctx.lineWidth = 1.5 * devicePixelRatio;
            ctx.beginPath();
            ctx.moveTo(left, u.valToPos(lo, "y", true));
            ctx.lineTo(left, u.valToPos(hi, "y", true));
            ctx.stroke();
            ctx.restore();
          },
        ],
      },
    }),
    [colours],
  );
  const data = useMemo<uPlot.AlignedData>(() => {
    const { pairs, value, low, high } = eloSeries(points);
    return [pairs, value, low, high];
  }, [points]);
  const ref = useUPlot(options, data);
  return (
    <div className="relative">
      <div ref={ref} data-testid="elo-chart" data-points={points.length} />
      {points.length === 0 && (
        <p className="text-muted-foreground absolute inset-0 grid place-items-center text-sm">
          Elo appears once the first pairs finish.
        </p>
      )}
    </div>
  );
}

/** The LLR against pairs played, between the Wald bounds at which the SPRT stops. */
export function LlrChart({
  points,
  lower,
  upper,
}: {
  points: ResultsPoint[];
  lower: number;
  upper: number;
}) {
  const colours = useChartColours();
  const options = useMemo<ChartOptions>(
    () => ({
      height: 260,
      legend: { show: false },
      ...byCount("Pairs", colours),
      series: [
        {},
        { label: "LLR", stroke: colours.line, width: 2, points: { show: lonePoint, size: 8 } },
        { label: "Fail", stroke: colours.fail, dash: [6, 4], points: { show: false } },
        { label: "Pass", stroke: colours.pass, dash: [6, 4], points: { show: false } },
      ],
    }),
    [colours],
  );
  const data = useMemo<uPlot.AlignedData>(() => {
    const charted = points.flatMap((p) => (p.llr == null ? [] : [{ pairs: p.pairs, llr: p.llr }]));
    // The LLR starts at 0. The bounds span the pairs played, or 0-1 before any.
    const pairs = charted.length > 0 ? [0, ...charted.map((p) => p.pairs)] : [0, 1];
    const llr = charted.length > 0 ? [0, ...charted.map((p) => p.llr)] : [null, null];
    return [pairs, llr, pairs.map(() => lower), pairs.map(() => upper)];
  }, [points, lower, upper]);
  const ref = useUPlot(options, data);
  return <div ref={ref} data-testid="llr-chart" data-points={points.length} />;
}

/**
 * `names`, or the array the last render returned while the names are the same. Every
 * event brings a new copy of the test, so this keeps the chart from being drawn anew
 * when only its data changed.
 */
function useSameNames(names: string[]): string[] {
  const kept = useRef(names);
  const same =
    kept.current.length === names.length &&
    kept.current.every((name, index) => name === names[index]);
  if (!same) kept.current = names;
  return kept.current;
}

/**
 * Each SPSA parameter's (value − start) / c against Iterations played, one line per
 * parameter. Clicking a legend entry shows that parameter alone; clicking it again
 * shows them all.
 */
export function SpsaChart({ spsa, samples }: { spsa: SpsaSettings; samples: SpsaSample[] }) {
  const names = useSameNames(spsa.parameters.map((p) => p.name));
  const colours = useChartColours();
  const options = useMemo<ChartOptions>(
    () => ({
      height: 300,
      legend: { isolate: true },
      ...byCount("Iterations", colours),
      series: [
        { label: "Iterations" },
        ...names.map((name, index) => ({
          label: name,
          stroke: PALETTE[index % PALETTE.length],
          width: 2,
          points: { show: lonePoint, size: 6 },
          value: (_u: uPlot, value: number | null) => (value == null ? "–" : value.toFixed(3)),
        })),
      ],
    }),
    [names, colours],
  );
  const data = useMemo<uPlot.AlignedData>(() => {
    const { iterations, series } = spsaSeries(spsa, samples);
    return [iterations, ...series.map((line) => line.values)];
  }, [spsa, samples]);
  const ref = useUPlot(options, data);
  return <div ref={ref} data-testid="spsa-chart" />;
}
