// PROTOTYPE, throwaway. Shell, routing, switcher and small widgets shared by every variant.
import { useEffect, type ReactNode } from "react";
import { type Worker, type WorkerState, SERVER_VERSION } from "./data";

export function getParams() { return new URLSearchParams(location.search); }
export function go(patch: Record<string, string | null>) {
  const p = getParams();
  for (const [k, v] of Object.entries(patch)) v == null ? p.delete(k) : p.set(k, v);
  history.pushState(null, "", `?${p}`);
  dispatchEvent(new PopStateEvent("popstate"));
  scrollTo(0, 0);
}

export function Switcher({ variants, names, current }: { variants: string[]; names: Record<string, string>; current: string }) {
  const idx = Math.max(0, variants.indexOf(current));
  const step = (d: number) => go({ variant: variants[(idx + d + variants.length) % variants.length] });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = document.activeElement as HTMLElement | null;
      if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable)) return;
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

export function Shell({ children, section, extraNav }: { children: ReactNode; section: string; extraNav?: { key: string; label: string }[] }) {
  const nav = [{ key: "tests", label: "Tests" }, { key: "engines", label: "Engines" }, { key: "workers", label: "Workers" }, ...(extraNav ?? []), { key: "settings", label: "Settings" }];
  return <div className="min-h-screen pb-20">
    <header className="border-b border-zinc-800 bg-zinc-900/60 backdrop-blur sticky top-0 z-40">
      <div className="mx-auto max-w-[1400px] px-4 h-12 flex items-center gap-6 text-sm">
        <span className="font-bold tracking-tight">plyforge</span>
        <nav className="flex gap-4 text-zinc-400">
          {nav.map((n) => <button key={n.key} onClick={() => go({ view: n.key, id: null })} className={section === n.key ? "text-white" : "hover:text-white"}>{n.label}</button>)}
        </nav>
        <div className="flex-1" />
        <span className="text-xs text-zinc-500">server {SERVER_VERSION}</span>
        <span className="flex items-center gap-1.5 text-xs text-emerald-400"><span className="size-1.5 rounded-full bg-emerald-400 animate-pulse" />live</span>
        <span className="rounded-full bg-zinc-700 size-7 grid place-items-center text-xs" title="prozn (Approver)">PZ</span>
      </div>
    </header>
    <main className="mx-auto max-w-[1400px] px-4 py-5">{children}</main>
  </div>;
}

export function Panel({ title, right, children, className = "", pad = true }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string; pad?: boolean }) {
  return <section className={`rounded-lg border border-zinc-800 bg-zinc-900/50 ${className}`}>
    {title && <div className="flex items-center justify-between gap-2 px-3 py-2 border-b border-zinc-800 text-xs uppercase tracking-wider text-zinc-400"><span>{title}</span>{right}</div>}
    <div className={pad ? "p-3" : ""}>{children}</div>
  </section>;
}

type Tone = "red" | "amber" | "sky" | "zinc" | "emerald" | "violet";
const tones: Record<Tone, string> = {
  red: "bg-rose-500/15 text-rose-300 ring-rose-500/30", amber: "bg-amber-500/15 text-amber-300 ring-amber-500/30", sky: "bg-sky-500/15 text-sky-300 ring-sky-500/30",
  zinc: "bg-zinc-500/15 text-zinc-300 ring-zinc-500/30", emerald: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30", violet: "bg-violet-500/15 text-violet-300 ring-violet-500/30",
};
export function Badge({ tone = "zinc", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return <span title={title} className={`inline-flex items-center gap-1 whitespace-nowrap rounded px-1.5 py-0.5 text-xs font-medium ring-1 ${tones[tone]}`}>{children}</span>;
}

export function StateBadge({ s }: { s: WorkerState }) {
  const t: Record<WorkerState, Tone> = { playing: "emerald", idle: "zinc", offline: "zinc", disabled: "red" };
  return <Badge tone={t[s]}>{s === "playing" && <span className="size-1.5 rounded-full bg-emerald-400 animate-pulse" />}{s === "disabled" ? "Disabled" : s}</Badge>;
}

/** Every problem badge a worker row can carry, in one place. */
export function WorkerBadges({ w, compact = false }: { w: Worker; compact?: boolean }) {
  return <span className="inline-flex flex-wrap gap-1">
    {w.versionFlag && <Badge tone={w.versionFlag === "Needs upgrade" ? "red" : "amber"} title={`worker ${w.version}, server ${SERVER_VERSION}`}>{w.versionFlag}</Badge>}
    {w.blocks.length > 0 && <Badge tone="red" title={w.blocks.map((b) => `${b.testLabel}: ${b.reason}`).join("\n")}>{compact ? `Blocked ×${w.blocks.length}` : `Blocked in ${w.blocks.length} test${w.blocks.length > 1 ? "s" : ""}`}</Badge>}
    {w.badges.map((b) => <Badge key={b} tone="amber">{b}</Badge>)}
    {w.factor > 3 && <Badge tone="amber" title="Over the 3× slow-worker limit for most tests">Too slow</Badge>}
  </span>;
}

export function Btn({ children, onClick, danger, primary }: { children: ReactNode; onClick?: () => void; danger?: boolean; primary?: boolean }) {
  return <button onClick={onClick} className={`rounded border px-2.5 py-1 text-sm ${primary ? "border-sky-600 bg-sky-600/20 text-sky-200 hover:bg-sky-600/30" : danger ? "border-rose-800 text-rose-300 hover:bg-rose-950" : "border-zinc-700 hover:bg-zinc-800"}`}>{children}</button>;
}

export function KV({ rows, w = "w-36" }: { rows: [string, ReactNode][]; w?: string }) {
  return <dl className="text-sm">
    {rows.map(([k, v]) => <div key={k} className="flex gap-3 border-b border-zinc-800/60 py-1 last:border-0"><dt className={`${w} shrink-0 text-zinc-500`}>{k}</dt><dd className="min-w-0 break-words">{v}</dd></div>)}
  </dl>;
}

/** Little grid of squares: one per logical core class unit, lit when in use. */
export function CoreMap({ w, size = 8 }: { w: Worker; size?: number }) {
  const cells = w.coreClasses.flatMap((c) => Array.from({ length: Math.min(c.count, 64) }, (_, i) => ({ cls: c.name, on: i < c.inUse })));
  return <div className="flex flex-wrap gap-[2px]" style={{ maxWidth: size * 17 + 40 }} title={`${w.coreUse} · CPUs ${w.cpuList}`}>
    {cells.map((c, i) => <span key={i} style={{ width: size, height: size }}
      className={`rounded-[2px] ${c.on ? (c.cls === "E" ? "bg-violet-400" : c.cls === "?" ? "bg-amber-400" : "bg-sky-400") : c.cls === "E" ? "bg-violet-900/60" : "bg-zinc-700"}`} />)}
    {w.coreClasses.some((c) => c.count > 64) && <span className="text-[10px] text-zinc-500 ml-1">+{w.coreClasses.reduce((a, c) => a + Math.max(0, c.count - 64), 0)}</span>}
  </div>;
}

export function Spark({ ys, w = 80, h = 18 }: { ys: number[]; w?: number; h?: number }) {
  const max = Math.max(...ys, 1);
  return <svg width={w} height={h}>{ys.map((y, i) => <rect key={i} x={(i * w) / ys.length} width={w / ys.length - 1} y={h - (y / max) * h} height={(y / max) * h} className="fill-sky-500/70" />)}</svg>;
}
export const weekly = (w: { games: { d7: number; d30: number } }, seed: number) =>
  Array.from({ length: 14 }, (_, i) => (w.games.d30 / 30) * (0.5 + ((i * 7 + seed * 13) % 10) / 10) * (i >= 7 && w.games.d7 === 0 ? 0 : 1));

export function SourceTag({ s }: { s: string }) {
  return <span className={`ml-2 rounded px-1 text-[10px] ring-1 ${s === "Instance" ? "text-zinc-400 ring-zinc-700" : "text-sky-300 ring-sky-700/60"}`}>{s}</span>;
}
