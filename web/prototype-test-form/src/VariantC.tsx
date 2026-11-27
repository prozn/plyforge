// PROTOTYPE, throwaway. Variant C, "Layer table": every setting is a row and every layer of the stack is a
// column (Instance → Engine → Preset → This test → Effective), so where each value came from is never hidden.
import type { Api } from "./api";
import { ENGINES, GROUPS, SETTINGS, appliesTo, fieldKey, presetsFor, resolve, type SettingDef, type Side } from "./model";
import { EnginePicker, Field, RevisionInput, SettingInput, TypeTabs, inputCls } from "./shared";

function Row({ a, def, side }: { a: Api; def: SettingDef; side?: Side }) {
  const r = resolve(a.s, def, side);
  const winnerIdx = r.chain.findIndex((c) => c.layer === r.source);
  const cell = (i: number) => {
    const c = r.chain[i];
    const has = c.value !== undefined && c.value !== "";
    return <td key={i} className={`px-2 py-1 font-mono text-xs whitespace-nowrap ${!has ? "text-zinc-700" : i === winnerIdx ? "text-zinc-100" : "text-zinc-600 line-through"}`}>
      {has ? c.value : "·"}
      {side && i === 1 && has && a.s.engine.dev !== a.s.engine.base && <span className="ml-1 not-italic text-[10px] text-sky-400 no-underline">({c.name})</span>}
    </td>;
  };
  return <tr className={`border-t border-zinc-800/70 ${r.source === "form" ? "bg-amber-500/5" : ""}`}>
    <td className="px-2 py-1 text-sm text-zinc-300 whitespace-nowrap">
      {side && <span className={`mr-1.5 text-[10px] font-semibold rounded px-1 ${side === "dev" ? "bg-emerald-500/15 text-emerald-300" : "bg-zinc-700 text-zinc-300"}`}>{side === "dev" ? "DEV" : "BASE"}</span>}
      {def.label}
    </td>
    {cell(0)}{cell(1)}{cell(2)}
    <td className="px-2 py-0.5 w-56"><SettingInput compact s={a.s} def={def} side={side} r={r} set={(v) => a.setOverride(fieldKey(def, side), v)} /></td>
    <td className="px-2 py-1 font-mono text-xs text-zinc-100 whitespace-nowrap">{r.value || "–"}</td>
  </tr>;
}

export function VariantC({ a }: { a: Api }) {
  const { s } = a;
  return <div className="max-w-6xl mx-auto px-4 py-6 space-y-5">
    <div className="flex flex-wrap items-center gap-3">
      <h1 className="text-xl font-semibold">New test</h1>
      <TypeTabs s={s} set={a.setType} />
      <input value={s.title} onChange={(e) => a.setTitle(e.target.value)} placeholder="Title (optional)" className={`${inputCls} max-w-xs`} />
      <button className="ml-auto rounded-md bg-sky-600 hover:bg-sky-500 px-4 py-2 text-sm font-semibold">Create test</button>
    </div>

    <div className="grid md:grid-cols-[1fr_1fr_14rem] gap-4">
      {(["dev", "base"] as Side[]).map((side) => <div key={side} className="grid grid-cols-[8rem_1fr] gap-2 items-start">
        <Field label={side === "dev" ? "Dev engine" : "Base engine"}><EnginePicker value={s.engine[side]} onChange={(e) => a.setEngine(side, e)} /></Field>
        <Field label="Revision"><RevisionInput s={s} side={side} onChange={(v) => a.setRevision(side, v)} /></Field>
      </div>)}
      <Field label="Preset">
        <select value={s.preset} onChange={(e) => a.setPreset(e.target.value)} className={inputCls}>
          <option value="">None</option>
          {presetsFor(s).map((p) => <option key={p}>{p}</option>)}
        </select>
      </Field>
    </div>

    <div className="overflow-x-auto rounded-xl ring-1 ring-zinc-800 bg-zinc-900/60">
      <table className="w-full text-left">
        <thead className="text-[11px] uppercase tracking-wide text-zinc-500">
          <tr>
            <th className="px-2 py-2">Setting</th>
            <th className="px-2 py-2">Instance · {s.type}</th>
            <th className="px-2 py-2 text-sky-400">{ENGINES[s.engine.dev].name} · {s.type}</th>
            <th className="px-2 py-2 text-violet-400">Preset{s.preset ? ` · ${s.preset}` : ""}</th>
            <th className="px-2 py-2 text-amber-400">This test</th>
            <th className="px-2 py-2 text-zinc-200">Effective</th>
          </tr>
        </thead>
        <tbody>
          {GROUPS.map((g) => {
            const defs = SETTINGS.filter((d) => d.group === g && appliesTo(d, s.type));
            if (!defs.length) return null;
            return [
              <tr key={g}><td colSpan={6} className="px-2 pt-3 pb-1 text-xs font-semibold text-zinc-400">{g}</td></tr>,
              ...defs.flatMap((d) => d.side
                ? [<Row key={`dev.${d.key}`} a={a} def={d} side="dev" />, <Row key={`base.${d.key}`} a={a} def={d} side="base" />]
                : [<Row key={d.key} a={a} def={d} />]),
            ];
          })}
        </tbody>
      </table>
    </div>
  </div>;
}
