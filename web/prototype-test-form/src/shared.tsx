// PROTOTYPE, throwaway. Small widgets shared by the variants: routing, switcher, source chip, inputs, snapshot panel.
import { useEffect, useState, type ReactNode } from "react";
import {
  ENGINES, LAYER_LABEL, LAYER_TONE, optionsFor, resolveRef, snapshot,
  type EngineId, type FormState, type Layer, type Resolved, type SettingDef, type Side,
} from "./model";

export function getParams() { return new URLSearchParams(location.search); }
export function go(patch: Record<string, string | null>) {
  const p = getParams();
  for (const [k, v] of Object.entries(patch)) v == null ? p.delete(k) : p.set(k, v);
  history.replaceState(null, "", `?${p}`);
  dispatchEvent(new PopStateEvent("popstate"));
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

export function Chip({ layer, name, title }: { layer: Layer; name?: string; title?: string }) {
  return <span title={title} className={`inline-flex shrink-0 items-center rounded px-1.5 py-px text-[11px] font-medium ring-1 ${LAYER_TONE[layer]}`}>
    {layer === "form" ? "changed" : name ?? LAYER_LABEL[layer]}
  </span>;
}

export const chainTitle = (r: Resolved) => r.chain.map((c) => `${LAYER_LABEL[c.layer]} (${c.name}): ${c.value === undefined || c.value === "" ? "–" : c.value}`).join("\n");
export const sourceName = (r: Resolved) => r.source === "engine" || r.source === "preset" ? r.chain.find((c) => c.layer === r.source)!.name : undefined;

export const inputCls = "w-full rounded-md bg-zinc-900 ring-1 ring-zinc-700 px-2 py-1.5 text-sm focus:outline-none focus:ring-sky-500";

/** One setting's input. Shows the inherited value as placeholder when not overridden. */
export function SettingInput({ s, def, side, r, set, compact, autoFocus }: {
  s: FormState; def: SettingDef; side?: Side; r: Resolved; set: (v: string | undefined) => void; compact?: boolean; autoFocus?: boolean;
}) {
  const opts = optionsFor(def, s, side);
  const overridden = r.source === "form";
  const ring = overridden ? "ring-amber-500/60" : "ring-zinc-700";
  const inherited = r.chain.slice(0, 3).reduce((v, c) => (c.value ? c.value : v), "");
  if (opts) return (
    <select autoFocus={autoFocus} value={overridden ? r.value : ""} onChange={(e) => set(e.target.value || undefined)}
      className={`${inputCls} ${ring} ${overridden ? "" : "text-zinc-400"} ${compact ? "py-1" : ""}`}>
      <option value="">{inherited || "–"} (default)</option>
      {opts.map((o) => <option key={o} value={o}>{o}</option>)}
    </select>
  );
  return <input autoFocus={autoFocus} value={overridden ? r.value : ""} placeholder={inherited || "–"} onChange={(e) => set(e.target.value === "" ? undefined : e.target.value)}
    className={`${inputCls} ${ring} placeholder:text-zinc-400 ${compact ? "py-1" : ""}`} />;
}

export function EnginePicker({ value, onChange }: { value: EngineId; onChange: (e: EngineId) => void }) {
  return <select value={value} onChange={(e) => onChange(e.target.value as EngineId)} className={inputCls}>
    {Object.entries(ENGINES).map(([id, e]) => <option key={id} value={id}>{e.name}</option>)}
  </select>;
}

export function RevisionInput({ s, side, onChange }: { s: FormState; side: Side; onChange: (v: string) => void }) {
  const eng = s.engine[side];
  const ref = s.revision[side];
  const effective = ref || (side === "base" ? ENGINES[eng].baseRef : "");
  const res = resolveRef(eng, effective);
  return <div>
    <input value={ref} onChange={(e) => onChange(e.target.value)}
      placeholder={side === "dev" ? "branch, tag or SHA (required)" : `${ENGINES[eng].baseRef} (default)`}
      className={`${inputCls} font-mono`} />
    <div className="mt-1 h-4 text-xs font-mono">
      {res?.error ? <span className="text-rose-400">{res.error}</span>
        : res ? <span className="text-zinc-400">→ {res.sha} · {res.bench ? <>Bench: {res.bench.toLocaleString()}</> : <span className="text-amber-400">no "Bench:" in commit message</span>}</span>
        : <span className="text-zinc-600">resolved to a commit when created</span>}
    </div>
  </div>;
}

export function SnapshotPanel({ s }: { s: FormState }) {
  const [open, setOpen] = useState(false);
  return <div className="mt-8 rounded-lg ring-1 ring-dashed ring-fuchsia-500/40 bg-fuchsia-950/10 text-xs">
    <button onClick={() => setOpen(!open)} className="w-full text-left px-3 py-2 text-fuchsia-300">
      {open ? "▾" : "▸"} PROTOTYPE state: the snapshot this test would store ({Object.keys(s.overrides).length} override{Object.keys(s.overrides).length === 1 ? "" : "s"})
    </button>
    {open && <pre className="px-3 pb-3 overflow-x-auto text-zinc-300">{JSON.stringify({ overrides: s.overrides, snapshot: snapshot(s) }, null, 2)}</pre>}
  </div>;
}

export function Field({ label, children, hint }: { label: ReactNode; children: ReactNode; hint?: string }) {
  return <label className="block">
    <span className="block text-xs font-medium text-zinc-400 mb-1">{label}</span>
    {children}
    {hint && <span className="block text-[11px] text-zinc-600 mt-0.5">{hint}</span>}
  </label>;
}

export function TypeTabs({ s, set }: { s: FormState; set: (t: FormState["type"]) => void }) {
  return <div className="inline-flex rounded-lg bg-zinc-900 ring-1 ring-zinc-800 p-0.5">
    {(["SPRT", "Fixed-games", "SPSA"] as const).map((t) =>
      <button key={t} onClick={() => set(t)} className={`px-3 py-1 rounded-md text-sm ${s.type === t ? "bg-zinc-700 text-white" : "text-zinc-400 hover:text-white"}`}>{t}</button>)}
  </div>;
}

/** Bench per side: read from the commit's "Bench:" line, or typed when the workflow doesn't put it there. */
export function BenchInput({ s, side, onChange }: { s: FormState; side: Side; onChange: (v: string) => void }) {
  const eng = s.engine[side];
  const ref = s.revision[side] || (side === "base" ? ENGINES[eng].baseRef : "");
  const res = resolveRef(eng, ref);
  const fromCommit = res?.bench;
  const typed = s.bench[side];
  const missing = !!res && !res.error && !fromCommit && !typed;
  return <div>
    <input value={typed} onChange={(e) => onChange(e.target.value)} inputMode="numeric"
      placeholder={fromCommit ? `${fromCommit.toLocaleString()} (from commit)` : res ? "required: no Bench: in commit" : "Bench (read from commit)"}
      className={`${inputCls} font-mono placeholder:text-zinc-400 ${typed ? "ring-amber-500/60" : missing ? "ring-rose-500/60" : ""}`} />
    {typed && fromCommit && Number(typed.replace(/[^0-9]/g, "")) !== fromCommit &&
      <div className="mt-1 text-[11px] text-amber-400">differs from the commit's Bench: {fromCommit.toLocaleString()}; typed value wins</div>}
  </div>;
}
