// PROTOTYPE, throwaway. Variant B, "Summary + overrides": you fill in only what is never defaulted (sides,
// revisions, preset). Everything else is a read-only, Copy-block-style summary; click a line to change it,
// and changed lines collect at the top as a diff against the defaults.
import { useState } from "react";
import type { Api } from "./api";
import { GROUPS, SETTINGS, appliesTo, fieldKey, presetsFor, resolve, type SettingDef, type Side } from "./model";
import { BenchInput, Chip, EnginePicker, RevisionInput, SettingInput, TypeTabs, chainTitle, inputCls, sourceName } from "./shared";

interface Item { def: SettingDef; side?: Side }

function Line({ a, it, editing, setEditing }: { a: Api; it: Item; editing: boolean; setEditing: (b: boolean) => void }) {
  const { def, side } = it;
  const r = resolve(a.s, def, side);
  const k = fieldKey(def, side);
  const label = side ? `${side === "dev" ? "Dev" : "Base"} ${def.label.toLowerCase()}` : def.label;
  const lower = r.chain.slice(0, 3).reduce((v, c) => (c.value ? c.value : v), "");
  return <div className={`group grid grid-cols-[11rem_1fr_auto] items-center gap-3 px-3 py-1 font-mono text-[13px] ${r.source === "form" ? "bg-amber-500/5" : "hover:bg-zinc-800/40"}`}>
    <span className="text-zinc-400 truncate">{label}</span>
    {editing
      ? <div className="flex gap-2 items-center" onKeyDown={(e) => { if (e.key === "Enter" || e.key === "Escape") { e.preventDefault(); setEditing(false); } }}><div className="flex-1"><SettingInput compact autoFocus s={a.s} def={def} side={side} r={r} set={(v) => a.setOverride(k, v)} /></div>
          <button onClick={() => setEditing(false)} className="text-xs text-sky-400">done</button></div>
      : <button onClick={() => setEditing(true)} className="text-left truncate">
          <span className={r.source === "form" ? "text-amber-200" : "text-zinc-100"}>{r.value || "–"}</span>
          {r.source === "form" && <span className="ml-2 text-zinc-600 line-through">{lower || "–"}</span>}
          <span className="ml-2 text-xs text-zinc-600 opacity-0 group-hover:opacity-100">edit</span>
        </button>}
    <span className="flex gap-1 items-center">
      <Chip layer={r.source} name={sourceName(r)} title={chainTitle(r)} />
      {r.source === "form" && <button title="back to default" onClick={() => a.setOverride(k, undefined)} className="text-zinc-500 hover:text-amber-300 text-xs">↺</button>}
    </span>
  </div>;
}

export function VariantB({ a }: { a: Api }) {
  const { s } = a;
  // While a line is being edited it stays in the section it started in; it moves only when editing is done.
  const [editing, setEditingRaw] = useState<{ key: string; wasChanged: boolean } | null>(null);
  const setEditingKey = (k: string | null) => setEditingRaw(k ? { key: k, wasChanged: s.overrides[k] !== undefined } : null);
  const items: Item[] = [];
  for (const g of GROUPS) for (const def of SETTINGS.filter((d) => d.group === g && appliesTo(d, s.type)))
    if (def.side) items.push({ def, side: "dev" }, { def, side: "base" }); else items.push({ def });
  const key = (it: Item) => fieldKey(it.def, it.side);
  const isChanged = (it: Item) => editing?.key === key(it) ? editing.wasChanged : s.overrides[key(it)] !== undefined;
  const changed = items.filter(isChanged);
  const rest = items.filter((it) => !isChanged(it));
  const render = (it: Item) => <Line key={key(it)} a={a} it={it} editing={editing?.key === key(it)} setEditing={(b) => setEditingKey(b ? key(it) : null)} />;

  return <div className="max-w-6xl mx-auto px-4 py-6 grid lg:grid-cols-[22rem_1fr] gap-6">
    <aside className="space-y-4">
      <h1 className="text-xl font-semibold">New test</h1>
      <TypeTabs s={s} set={a.setType} />
      {(["dev", "base"] as Side[]).map((side) => <div key={side} className="rounded-xl bg-zinc-900/60 ring-1 ring-zinc-800 p-3 space-y-2">
        <div className="text-xs font-semibold text-zinc-300">{side === "dev" ? "Dev" : "Base"}</div>
        <EnginePicker value={s.engine[side]} onChange={(e) => a.setEngine(side, e)} />
        <RevisionInput s={s} side={side} onChange={(v) => a.setRevision(side, v)} />
        <div className="text-[11px] font-medium text-zinc-500">Bench</div>
        <BenchInput s={s} side={side} onChange={(v) => a.setBench(side, v)} />
      </div>)}
      <div>
        <div className="text-xs font-medium text-zinc-400 mb-1">Preset</div>
        <div className="flex flex-wrap gap-1.5">
          {["", ...presetsFor(s)].map((p) => <button key={p} onClick={() => a.setPreset(p)}
            className={`rounded-full px-3 py-1 text-sm ring-1 ${s.preset === p ? "bg-violet-500/20 ring-violet-400 text-violet-200" : "ring-zinc-700 text-zinc-400 hover:text-white"}`}>{p || "None"}</button>)}
        </div>
      </div>
      <input value={s.title} onChange={(e) => a.setTitle(e.target.value)} placeholder="Title (optional)" className={inputCls} />
      <textarea placeholder="Description" rows={2} className={inputCls} />
      <button className="w-full rounded-md bg-sky-600 hover:bg-sky-500 px-4 py-2 text-sm font-semibold">Create test</button>
    </aside>

    <main className="rounded-xl bg-zinc-900/60 ring-1 ring-zinc-800 overflow-hidden">
      <div className="px-3 py-2 border-b border-zinc-800 flex items-center gap-2 text-sm">
        <span className="font-semibold">Settings</span>
        <span className="text-zinc-500 text-xs">click any value to change it · Enter when done</span>
        {changed.length > 0 && <button onClick={a.resetAll} className="ml-auto text-xs text-zinc-500 hover:text-amber-300">↺ reset all</button>}
      </div>
      {changed.length > 0 && <div className="border-b border-amber-500/20">
        <div className="px-3 pt-2 pb-1 text-[11px] uppercase tracking-wide text-amber-400">Changed from defaults ({changed.length})</div>
        {changed.map(render)}
      </div>}
      <div className="py-1">
        <div className="px-3 pt-2 pb-1 text-[11px] uppercase tracking-wide text-zinc-500">From defaults</div>
        {rest.map(render)}
      </div>
    </main>
  </div>;
}
