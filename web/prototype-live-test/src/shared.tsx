// PROTOTYPE, throwaway. Bits shared by all variants: chart wrapper, switcher, tiny widgets.
import { useEffect, useRef, type ReactNode } from "react";
import uPlot from "uplot";
import { LLR_BOUND, type Test, type WorkerStatus, stats, pairs, etaSeconds, fmtDur } from "./sim";

// ---------- routing ----------
export function getParams() {
  return new URLSearchParams(location.search);
}
export function go(patch: Record<string, string | null>) {
  const p = getParams();
  for (const [k, v] of Object.entries(patch)) v == null ? p.delete(k) : p.set(k, v);
  history.pushState(null, "", `?${p}`);
  dispatchEvent(new PopStateEvent("popstate"));
}

// ---------- floating variant switcher ----------
export function Switcher({ variants, names, current }: { variants: string[]; names: Record<string, string>; current: string }) {
  const idx = Math.max(0, variants.indexOf(current));
  const step = (d: number) => go({ variant: variants[(idx + d + variants.length) % variants.length] });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = document.activeElement as HTMLElement | null;
      if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable)) return;
      if (e.key === "ArrowLeft") step(-1);
      if (e.key === "ArrowRight") step(1);
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });
  if (import.meta.env.PROD) return null;
  return (
    <div className="fixed bottom-4 left-1/2 -translate-x-1/2 z-50 flex items-center gap-3 rounded-full bg-fuchsia-600 text-white px-3 py-1.5 shadow-2xl ring-2 ring-white/70 text-sm font-semibold">
      <button onClick={() => step(-1)} className="px-2 hover:bg-white/20 rounded-full">←</button>
      <span>PROTOTYPE · {current} ({names[current]})</span>
      <button onClick={() => step(1)} className="px-2 hover:bg-white/20 rounded-full">→</button>
    </div>
  );
}

// ---------- uPlot wrapper ----------
export interface Series { label: string; color: string; width?: number; dash?: number[]; fill?: string }
export function Chart({ data, series, height = 260, yRange, hlines = [], xLabel = "pairs" }: {
  data: number[][]; series: Series[]; height?: number; yRange?: [number, number]; hlines?: { y: number; color: string }[]; xLabel?: string;
}) {
  const el = useRef<HTMLDivElement>(null);
  const plot = useRef<uPlot | null>(null);
  const key = series.map((s) => s.label).join("|") + JSON.stringify(yRange) + height;
  useEffect(() => {
    if (!el.current) return;
    const w = el.current.clientWidth;
    const opts: uPlot.Options = {
      width: w, height,
      legend: { show: series.length > 1 },
      cursor: { drag: { x: true, y: false } },
      scales: { x: { time: false }, y: yRange ? { range: yRange } : {} },
      axes: [
        { stroke: "#a1a1aa", grid: { stroke: "#27272a" }, ticks: { stroke: "#3f3f46" }, label: xLabel, labelSize: 18 },
        { stroke: "#a1a1aa", grid: { stroke: "#27272a" }, ticks: { stroke: "#3f3f46" }, size: 50 },
      ],
      series: [{}, ...series.map((s) => ({ label: s.label, stroke: s.color, width: s.width ?? 1.5, dash: s.dash, fill: s.fill, points: { show: false } }))],
      hooks: {
        draw: [(u) => {
          const ctx = u.ctx;
          for (const h of hlines) {
            const y = u.valToPos(h.y, "y", true);
            ctx.save(); ctx.strokeStyle = h.color; ctx.setLineDash([6, 4]); ctx.lineWidth = 1.5;
            ctx.beginPath(); ctx.moveTo(u.bbox.left, y); ctx.lineTo(u.bbox.left + u.bbox.width, y); ctx.stroke(); ctx.restore();
          }
        }],
      },
    };
    plot.current = new uPlot(opts, data.map((d) => d.slice()) as uPlot.AlignedData, el.current);
    const ro = new ResizeObserver(() => plot.current?.setSize({ width: el.current!.clientWidth, height }));
    ro.observe(el.current);
    return () => { ro.disconnect(); plot.current?.destroy(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => { plot.current?.setData(data.map((d) => d.slice()) as uPlot.AlignedData, true); });
  return <div ref={el} className="w-full" />;
}

const PALETTE = ["#60a5fa", "#f472b6", "#34d399", "#fbbf24", "#a78bfa", "#fb923c", "#22d3ee", "#e879f9"];
export const color = (i: number) => PALETTE[i % PALETTE.length];

// Normalised SPSA param history: (value - start) / c, so all params share one axis.
export function spsaNormalised(t: Test): number[][] {
  const ps = t.params ?? [];
  const h = t.paramHistory;
  return [h.map((r) => r[0]), ...ps.map((p, i) => h.map((r) => (r[i + 1] - p.start) / p.c))];
}

// ---------- tiny widgets ----------
export function StateBadge({ t }: { t: Test }) {
  const map: Record<Test["state"], string> = {
    running: "bg-sky-500/15 text-sky-300 ring-sky-500/30",
    queued: "bg-zinc-500/15 text-zinc-300 ring-zinc-500/30",
    paused: "bg-amber-500/15 text-amber-300 ring-amber-500/30",
    passed: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
    failed: "bg-rose-500/15 text-rose-300 ring-rose-500/30",
    finished: "bg-violet-500/15 text-violet-300 ring-violet-500/30",
    cancelled: "bg-zinc-500/15 text-zinc-400 ring-zinc-500/30",
  };
  return <span className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium ring-1 ${map[t.state]}`}>
    {t.state === "running" && <span className="size-1.5 rounded-full bg-sky-400 animate-pulse" />}{t.state}
  </span>;
}

export function ProblemBadge({ t }: { t: Test }) {
  const bad = t.workers.filter((w) => w.status !== "playing" && w.status !== "idle");
  if (!bad.length) return null;
  const build = bad.some((w) => w.status === "build failing");
  return <span title={bad.map((w) => `${w.id}: ${w.status}`).join("\n")} className="inline-flex items-center rounded px-1.5 py-0.5 text-xs font-medium bg-rose-500/15 text-rose-300 ring-1 ring-rose-500/30">
    {build ? "Build failing" : `${bad.length} worker${bad.length > 1 ? "s" : ""} blocked`}
  </span>;
}

export const statusTone: Record<WorkerStatus, string> = {
  playing: "text-emerald-400", idle: "text-zinc-400", "build failing": "text-rose-400", "bench mismatch": "text-rose-400", "too slow": "text-amber-400", "time forfeits": "text-rose-400",
};

/** Horizontal LLR bar between the two Wald bounds. */
export function LlrBar({ llr, className = "" }: { llr: number; className?: string }) {
  const pct = ((llr + LLR_BOUND) / (2 * LLR_BOUND)) * 100;
  const col = llr >= 0 ? "bg-emerald-400" : "bg-rose-400";
  return <div className={`relative h-2 rounded-full bg-zinc-800 ${className}`}>
    <div className="absolute inset-y-0 left-1/2 w-px bg-zinc-600" />
    <div className={`absolute inset-y-0 rounded-full ${col}`} style={llr >= 0 ? { left: "50%", width: `${pct - 50}%` } : { left: `${pct}%`, width: `${50 - pct}%` }} />
  </div>;
}

export function ProgressBar({ frac, className = "" }: { frac: number; className?: string }) {
  return <div className={`h-2 rounded-full bg-zinc-800 ${className}`}><div className="h-full rounded-full bg-sky-400" style={{ width: `${Math.min(100, frac * 100)}%` }} /></div>;
}

/** One-number progress for any test type, 0..1 (SPRT: distance to nearest bound). */
export function progressOf(t: Test) {
  const n = pairs(t.penta);
  if (t.type === "SPRT") return Math.abs(t.llr ?? 0) / LLR_BOUND;
  if (t.type === "Fixed-games") return n / (t.targetPairs ?? 1);
  return n / (t.iterations ?? 1);
}

export function Sparkline({ ys, w = 90, h = 22, bounds }: { ys: number[]; w?: number; h?: number; bounds?: [number, number] }) {
  if (ys.length < 2) return <svg width={w} height={h} />;
  const lo = bounds ? bounds[0] : Math.min(...ys), hi = bounds ? bounds[1] : Math.max(...ys);
  const step = Math.max(1, Math.floor(ys.length / 60));
  const pts = ys.filter((_, i) => i % step === 0 || i === ys.length - 1);
  const d = pts.map((y, i) => `${(i / (pts.length - 1)) * w},${h - ((y - lo) / (hi - lo || 1)) * h}`).join(" ");
  const last = ys[ys.length - 1];
  return <svg width={w} height={h} className="overflow-visible">
    {bounds && <line x1={0} x2={w} y1={h / 2} y2={h / 2} stroke="#3f3f46" strokeDasharray="2 2" />}
    <polyline points={d} fill="none" stroke={last >= 0 ? "#34d399" : "#fb7185"} strokeWidth={1.5} />
  </svg>;
}

export function fmtElo(t: Test) {
  const s = stats(t.penta);
  if (s.n < 2) return "–";
  return `${s.elo >= 0 ? "+" : ""}${s.elo.toFixed(1)} ±${((s.hi - s.lo) / 2).toFixed(1)}`;
}
export const eta = (t: Test) => fmtDur(etaSeconds(t));
export const games = (t: Test) => (pairs(t.penta) * 2).toLocaleString();

export function Shell({ children, crumbs }: { children: ReactNode; crumbs?: ReactNode }) {
  return <div className="min-h-screen pb-20">
    <header className="border-b border-zinc-800 bg-zinc-900/60 backdrop-blur sticky top-0 z-40">
      <div className="mx-auto max-w-[1400px] px-4 h-12 flex items-center gap-6 text-sm">
        <button onClick={() => go({ view: "dashboard", test: null })} className="font-bold tracking-tight">plyforge</button>
        <nav className="flex gap-4 text-zinc-400">
          <button onClick={() => go({ view: "dashboard", test: null })} className="hover:text-white">Tests</button>
          <span>Engines</span><span>Workers</span><span>Settings</span>
        </nav>
        <div className="flex-1 text-zinc-500 truncate">{crumbs}</div>
        <span className="flex items-center gap-1.5 text-xs text-emerald-400"><span className="size-1.5 rounded-full bg-emerald-400 animate-pulse" />live</span>
        <span className="rounded-full bg-zinc-700 size-7 grid place-items-center text-xs">PZ</span>
      </div>
    </header>
    <main className="mx-auto max-w-[1400px] px-4 py-5">{children}</main>
  </div>;
}

export function Panel({ title, right, children, className = "" }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`rounded-lg border border-zinc-800 bg-zinc-900/50 ${className}`}>
    {title && <div className="flex items-center justify-between px-3 py-2 border-b border-zinc-800 text-xs uppercase tracking-wider text-zinc-400"><span>{title}</span>{right}</div>}
    <div className="p-3">{children}</div>
  </section>;
}

export function openTest(id: number) { go({ view: "test", test: String(id) }); }
