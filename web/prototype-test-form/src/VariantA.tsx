// PROTOTYPE, throwaway. Variant A, "Inline form": a classic sectioned form. Every field shows its inherited
// value as placeholder, a chip says where it came from, and changed fields turn amber with a reset link.
import type { Api } from "./api";
import { ENGINES, GROUPS, SETTINGS, appliesTo, fieldKey, presetsFor, resolve, type SettingDef, type Side } from "./model";
import { Chip, EnginePicker, Field, RevisionInput, SettingInput, TypeTabs, chainTitle, inputCls, sourceName } from "./shared";

function Row({ a, def, side }: { a: Api; def: SettingDef; side?: Side }) {
  const r = resolve(a.s, def, side);
  return <div>
    <div className="flex items-center gap-2 mb-1 min-h-5">
      <span className="text-xs font-medium text-zinc-400">{def.label}</span>
      <Chip layer={r.source} name={sourceName(r)} title={chainTitle(r)} />
      {r.source === "form" && <button onClick={() => a.setOverride(fieldKey(def, side), undefined)} className="ml-auto text-[11px] text-zinc-500 hover:text-amber-300">↺ reset</button>}
    </div>
    <SettingInput s={a.s} def={def} side={side} r={r} set={(v) => a.setOverride(fieldKey(def, side), v)} />
    {def.hint && <span className="block text-[11px] text-zinc-600 mt-0.5">{def.hint}</span>}
  </div>;
}

export function VariantA({ a }: { a: Api }) {
  const { s } = a;
  const sideDefs = SETTINGS.filter((d) => d.side);
  const n = Object.keys(s.overrides).length;
  return <div className="max-w-4xl mx-auto px-4 py-6 space-y-6">
    <div className="flex flex-wrap items-center gap-3">
      <h1 className="text-xl font-semibold">New test</h1>
      <TypeTabs s={s} set={a.setType} />
    </div>

    <section className="grid md:grid-cols-2 gap-4">
      {(["dev", "base"] as Side[]).map((side) => <div key={side} className="rounded-xl bg-zinc-900/60 ring-1 ring-zinc-800 p-4 space-y-3">
        <h2 className="text-sm font-semibold">{side === "dev" ? "Dev" : "Base"}</h2>
        <Field label="Engine"><EnginePicker value={s.engine[side]} onChange={(e) => a.setEngine(side, e)} /></Field>
        <Field label="Revision"><RevisionInput s={s} side={side} onChange={(v) => a.setRevision(side, v)} /></Field>
        <div className="border-t border-zinc-800 pt-3 grid grid-cols-2 gap-3">
          {sideDefs.map((d) => <div key={d.key} className={d.key === "uci" || d.key === "network" ? "col-span-2" : ""}><Row a={a} def={d} side={side} /></div>)}
        </div>
      </div>)}
    </section>

    <section className="rounded-xl bg-zinc-900/60 ring-1 ring-zinc-800 p-4 flex flex-wrap items-end gap-4">
      <div className="w-56"><Field label="Preset">
        <select value={s.preset} onChange={(e) => a.setPreset(e.target.value)} className={inputCls}>
          <option value="">None</option>
          {presetsFor(s).map((p) => <option key={p}>{p}</option>)}
        </select>
      </Field></div>
      <p className="text-xs text-zinc-500 pb-2 flex-1 min-w-48">
        Defaults below come from <Chip layer="instance" /> {s.type} defaults, then <Chip layer="engine" name={ENGINES[s.engine.dev].name} /> (Dev's engine)
        {s.preset && <>, then <Chip layer="preset" name={s.preset} /></>}. Anything you type is <Chip layer="form" />.
      </p>
    </section>

    {GROUPS.filter((g) => g !== "Per side").map((g) => {
      const defs = SETTINGS.filter((d) => d.group === g && appliesTo(d, s.type));
      if (!defs.length) return null;
      return <section key={g}>
        <h2 className="text-sm font-semibold text-zinc-300 mb-2">{g}</h2>
        <div className="grid sm:grid-cols-2 md:grid-cols-4 gap-4">{defs.map((d) => <Row key={d.key} a={a} def={d} />)}</div>
      </section>;
    })}

    <section className="grid md:grid-cols-2 gap-4">
      <Field label="Title (optional)"><input value={s.title} onChange={(e) => a.setTitle(e.target.value)} placeholder="defaults to the Dev revision" className={inputCls} /></Field>
      <Field label="Description"><input placeholder="what this change does" className={inputCls} /></Field>
    </section>

    <div className="flex items-center gap-3 border-t border-zinc-800 pt-4">
      <button className="rounded-md bg-sky-600 hover:bg-sky-500 px-4 py-2 text-sm font-semibold">Create test</button>
      <button className="rounded-md ring-1 ring-zinc-700 px-3 py-2 text-sm text-zinc-300 hover:bg-zinc-800">Save as Preset…</button>
      {n > 0 && <button onClick={a.resetAll} className="text-sm text-zinc-500 hover:text-amber-300">↺ reset {n} change{n > 1 ? "s" : ""}</button>}
    </div>
  </div>;
}
