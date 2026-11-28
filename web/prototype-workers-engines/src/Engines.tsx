// PROTOTYPE, throwaway. Three structurally different Engines pages, plus where Networks and Books are managed.
// A "Table + page": Engines table; one long Report-style Engine page; Books on an Engines › Books sub-tab.
// B "Tabs + Files": Engine list on the left, Engine in tabs on the right; a top-level Files page holds Books and every Engine's Networks.
// C "Defaults sheet": Engine cards with recent results; the Engine page is one monospace sheet like the test form's summary; Books under Settings.
import { useState, type ReactNode } from "react";
import { BOOKS, ENGINES, type Engine, short, fmtNps } from "./data";
import { Badge, Btn, KV, Panel, SourceTag, go } from "./shared";
import { Drawer } from "./Workers";

export const ENGINE_NAMES = { A: "Table + page", B: "Tabs + Files", C: "Defaults sheet" };
const byName = (n: string | null) => ENGINES.find((e) => e.name === n);
const TYPES = ["SPRT", "Fixed-games", "SPSA", "Per side"] as const;

export function EnginesView({ variant, id, sub }: { variant: string; id: string | null; sub: string | null }) {
  const [importing, setImporting] = useState(false);
  const imp = () => setImporting(true);
  const body = variant === "B" ? <VariantB id={id} onImport={imp} /> : variant === "C" ? <VariantC id={id} onImport={imp} /> : <VariantA id={id} sub={sub} onImport={imp} />;
  return <>{body}{importing && <ImportDialog onClose={() => setImporting(false)} />}</>;
}

// ------------------------------------------------------------------ shared pieces
function EngineBadges({ e }: { e: Engine }) {
  return <span className="inline-flex flex-wrap gap-1">
    {e.archived && <Badge>Archived</Badge>}
    {e.credential === "needed" && <Badge tone="red" title="Private repo; the read credential wasn't in the imported file">Credential needed</Badge>}
    {e.networks.some((n) => n.missing) && <Badge tone="amber" title="Referenced by hash, file not on this instance">File missing</Badge>}
  </span>;
}

function EngineActions({ e }: { e: Engine }) {
  return <div className="flex flex-wrap gap-2"><Btn primary onClick={() => go({ view: "tests" })}>New test</Btn><Btn>Export</Btn>{e.archived ? <Btn>Unarchive</Btn> : <Btn>Archive</Btn>}</div>;
}

function Repo({ e }: { e: Engine }) {
  return <KV rows={[
    ["Repository", <span className="font-mono text-xs">{e.repo}</span>], ["Host", e.host],
    ["Read credential", e.credential === "needed" ? <span className="text-rose-300">needed (private repo) · <button className="text-sky-300">Add credential</button></span> : e.credential === "set" ? "set · Replace" : <span className="text-zinc-500">none (public)</span>],
    ["Forks", e.forks.length ? <span className="space-y-0.5 block">{e.forks.map((f) => <span key={f.user} className="block font-mono text-xs">{f.user}: {f.url}</span>)}</span> : <span className="text-zinc-500">none</span>],
    ["Created", e.created],
  ]} />;
}

function Profiles({ e }: { e: Engine }) {
  return <div className="overflow-x-auto"><table className="w-full text-sm min-w-[720px]">
    <thead className="text-left text-xs text-zinc-500"><tr>{["Profile", "Build", "Compilers", "Requires", "Network var", "Reference NPS", "Bench check"].map((h) => <th key={h} className="font-normal py-1 pr-3">{h}</th>)}</tr></thead>
    <tbody>{e.profiles.map((p) => <tr key={p.name} className="border-t border-zinc-800/60 align-top">
      <td className="py-1.5 pr-3 font-medium">{p.name}{p.isDefault && <span className="ml-1 text-[10px] text-sky-300">default</span>}</td>
      <td className="pr-3 font-mono text-xs">cd {p.dir} && {p.makeArgs}</td><td className="pr-3 text-xs">{p.compilers.join(" → ")}</td>
      <td className="pr-3 text-xs text-zinc-400">{p.os.join("/")} · {p.cpu.join(" ")}</td><td className="pr-3 font-mono text-xs">{p.networkVar ?? "–"}</td>
      <td className="pr-3 num">{fmtNps(p.refNps)}</td><td>{p.benchCheck ? "on" : <span className="text-zinc-500">off</span>}</td>
    </tr>)}</tbody>
  </table></div>;
}

function Networks({ e, engineCol = false }: { e: Engine; engineCol?: boolean }) {
  if (!e.networks.length) return <p className="text-sm text-zinc-500">No Networks. This engine embeds its evaluation.</p>;
  return <table className="w-full text-sm">
    <thead className="text-left text-xs text-zinc-500"><tr>{[...(engineCol ? ["Engine"] : []), "Network", "SHA-256", "Size", "Added", "Used by", ""].map((h) => <th key={h} className="font-normal py-1 pr-3">{h}</th>)}</tr></thead>
    <tbody>{e.networks.map((n) => <tr key={n.sha} className="border-t border-zinc-800/60">
      {engineCol && <td className="pr-3">{e.name}</td>}
      <td className="py-1.5 pr-3">{n.name} {n.isDefault && <Badge tone="sky">default</Badge>} {n.missing && <Badge tone="amber">File missing</Badge>}</td>
      <td className="pr-3 font-mono text-xs text-zinc-400" title={n.sha}>{short(n.sha)}</td><td className="pr-3 text-zinc-400">{n.size}</td><td className="pr-3 text-zinc-500">{n.added} · {n.by}</td>
      <td className="pr-3 text-zinc-400">{n.usedBy ? `${n.usedBy} tests` : "–"}</td>
      <td className="text-right whitespace-nowrap text-xs">{n.missing ? <button className="text-sky-300">Upload file</button> : <>{!n.isDefault && <button className="text-sky-300 mr-3">Make default</button>}<button className="text-rose-300" title={n.isDefault ? "Refused: it is the Engine's default" : "Removes the file, keeps the row"}>Delete</button></>}</td>
    </tr>)}</tbody>
  </table>;
}

function AddFile({ what }: { what: string }) {
  return <span className="flex gap-2 normal-case tracking-normal"><button className="text-sky-300">Upload {what}</button><button className="text-sky-300">Import from URL</button></span>;
}

function Presets({ e }: { e: Engine }) {
  if (!e.presets.length) return <p className="text-sm text-zinc-500">No Presets.</p>;
  return <ul className="divide-y divide-zinc-800/60">{e.presets.map((p) => <li key={p.name} className="py-1.5 flex flex-wrap items-baseline gap-3 text-sm">
    <span className="font-medium w-24">{p.name}</span><span className="text-xs text-zinc-500 w-20">{p.type}</span><span className="font-mono text-xs text-zinc-300 flex-1">{p.values.join("  ")}</span><button className="text-xs text-sky-300">Edit</button>
  </li>)}</ul>;
}

function Defaults({ e }: { e: Engine }) {
  const [t, setT] = useState<(typeof TYPES)[number]>("SPRT");
  return <div>
    <div className="flex gap-1 mb-2">{TYPES.map((x) => <button key={x} onClick={() => setT(x)} className={`px-2 py-0.5 rounded text-xs ${t === x ? "bg-zinc-700 text-white" : "text-zinc-400 hover:text-white"}`}>{x}</button>)}</div>
    <pre className="rounded bg-zinc-950 border border-zinc-800 p-3 text-sm leading-6">{e.defaults[t].length ? e.defaults[t].map((d) => <div key={d.key}><span className="text-zinc-500 inline-block w-48">{d.key}</span>{d.value}<SourceTag s={d.source === "Engine" ? e.name : "Instance"} /></div>) : <span className="text-zinc-500">all from Instance</span>}</pre>
    <p className="text-xs text-zinc-500 mt-1">Click a value to set it on this Engine; values tagged Instance come from Settings.</p>
  </div>;
}

function Owners({ e }: { e: Engine }) {
  return <div className="flex flex-wrap items-center gap-2 text-sm">{e.owners.map((o, i) => <span key={o} className="rounded-full bg-zinc-800 px-2.5 py-0.5">{o}{i === 0 && <span className="text-zinc-500 text-xs"> (registered)</span>}</span>)}<button className="text-sky-300 text-xs">+ Add co-owner</button></div>;
}

function Recent({ e }: { e: Engine }) {
  const tone = { pass: "text-emerald-300", fail: "text-rose-300", run: "text-sky-300", neutral: "text-zinc-300" };
  return <ul className="text-sm space-y-1">{e.recent.map((r) => <li key={r.id} className="flex justify-between gap-3"><button onClick={() => go({ view: "tests" })} className="hover:underline">{r.label}</button><span className={tone[r.tone]}>{r.result}</span></li>)}</ul>;
}

function BooksTable() {
  return <table className="w-full text-sm">
    <thead className="text-left text-xs text-zinc-500"><tr>{["Book", "SHA-256", "Positions", "Size", "Source", "Default for", ""].map((h) => <th key={h} className="font-normal py-1 pr-3">{h}</th>)}</tr></thead>
    <tbody>{BOOKS.map((b) => <tr key={b.sha} className="border-t border-zinc-800/60">
      <td className="py-1.5 pr-3">{b.name} {b.instanceDefault && <Badge tone="sky">instance default</Badge>}</td><td className="pr-3 font-mono text-xs text-zinc-400" title={b.sha}>{short(b.sha)}</td>
      <td className="pr-3 num">{b.positions.toLocaleString()}</td><td className="pr-3 text-zinc-400">{b.size}</td><td className="pr-3 text-xs text-zinc-500">{b.source} · {b.added} · {b.by}</td>
      <td className="pr-3 text-xs text-zinc-400">{b.usedBy.join(", ") || "–"}</td>
      <td className="text-right text-xs"><button className="text-rose-300" title={b.usedBy.length ? "Refused while defaults or open tests use it" : ""}>Delete</button></td>
    </tr>)}</tbody>
  </table>;
}

export function ImportDialog({ onClose }: { onClose: () => void }) {
  const rows: [string, "New" | "Changed" | "Unchanged", string][] = [
    ["Build profile “release”", "Unchanged", ""], ["Build profile “tune”", "Changed", "make args: TUNE=1 → TUNE=1 PGO=off"], ["Preset “VLTC”", "New", "tc=180+1.8 bounds=[0.5, 2.5]"],
    ["Network obs-2611-l1-1536", "Unchanged", "5af11540bbfe"], ["Network obs-2612-l1-2048", "New", "File missing: 71c0e2a9d4b3 (source URL kept)"], ["SPRT default bounds", "Changed", "[0, 2] → [0.5, 2.5]"],
  ];
  const tone = { New: "emerald", Changed: "amber", Unchanged: "zinc" } as const;
  return <Drawer onClose={onClose}>
    <h2 className="text-lg font-semibold">Import Engine</h2>
    <div className="rounded border border-dashed border-zinc-700 p-4 text-sm text-zinc-400">obsidian.plyforge.yaml · <span className="text-zinc-300">matches existing Engine “Obsidian” by repository</span></div>
    <div className="flex gap-3 text-sm"><label className="flex gap-1.5 items-center"><input type="radio" name="m" defaultChecked />Update Obsidian</label><label className="flex gap-1.5 items-center"><input type="radio" name="m" />Create as new Engine</label></div>
    <Panel title="Preview (nothing is deleted)"><ul className="space-y-1 text-sm">{rows.map(([k, s, d]) => <li key={k} className="flex gap-3"><span className="w-24"><Badge tone={tone[s]}>{s}</Badge></span><span className="w-64">{k}</span><span className="text-xs text-zinc-500 font-mono">{d}</span></li>)}</ul></Panel>
    <div className="flex gap-2"><Btn primary onClick={onClose}>Apply 4 changes</Btn><Btn onClick={onClose}>Cancel</Btn></div>
  </Drawer>;
}

// ------------------------------------------------------------------ A: Table + page
function VariantA({ id, sub, onImport }: { id: string | null; sub: string | null; onImport: () => void }) {
  const [showArchived, setShowArchived] = useState(false);
  const e = byName(id);
  if (e) return <EnginePageA e={e} />;
  return <div className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-4"><h1 className="text-xl font-semibold">Engines</h1>
        <div className="flex gap-1 text-sm">{[["", "Engines"], ["books", "Books"]].map(([k, l]) => <button key={k} onClick={() => go({ sub: k || null })} className={`px-2.5 py-1 rounded ${(sub ?? "") === k ? "bg-zinc-700" : "text-zinc-400 hover:text-white"}`}>{l}</button>)}</div></div>
      {sub === "books" ? <AddFile what="Book" /> : <div className="flex gap-2"><Btn onClick={onImport}>Import Engine</Btn><Btn primary>Register Engine</Btn></div>}
    </div>
    {sub === "books" ? <Panel><BooksTable /><p className="text-xs text-zinc-500 mt-2">Books are shared by every Engine. Members can add Books; Approvers delete them; Admins set the instance default in Settings.</p></Panel> :
      <div className="overflow-x-auto rounded-lg border border-zinc-800"><table className="w-full text-sm min-w-[1000px]">
        <thead className="text-left text-xs text-zinc-500 bg-zinc-900"><tr>{["Engine", "Repository", "Owners", "Build profiles", "Default Network", "Tests", "Last test", ""].map((h) => <th key={h} className="font-normal px-2 py-1.5">{h}</th>)}</tr></thead>
        <tbody>{ENGINES.filter((x) => showArchived || !x.archived).map((x) => <tr key={x.name} onClick={() => go({ id: x.name })} className={`border-t border-zinc-800/60 hover:bg-zinc-900 cursor-pointer ${x.archived ? "opacity-60" : ""}`}>
          <td className="px-2 py-2 font-medium">{x.name}</td><td className="px-2 font-mono text-xs text-zinc-400">{x.repo}{x.private && " 🔒"}</td><td className="px-2">{x.owners.join(", ")}</td>
          <td className="px-2 text-zinc-400">{x.profiles.map((p) => p.name).join(", ")}</td><td className="px-2 text-zinc-400">{x.networks.find((n) => n.isDefault)?.name ?? "–"}</td>
          <td className="px-2 num">{x.tests.running} running · {x.tests.queued} queued · {x.tests.total}</td><td className="px-2 text-zinc-400">{x.lastTest}</td><td className="px-2"><EngineBadges e={x} /></td>
        </tr>)}</tbody>
      </table>
        <button onClick={() => setShowArchived(!showArchived)} className="px-2 py-1.5 text-xs text-sky-300">{showArchived ? "Hide" : "Show"} archived ({ENGINES.filter((x) => x.archived).length})</button>
      </div>}
  </div>;
}

function EnginePageA({ e }: { e: Engine }) {
  return <div className="space-y-4 max-w-5xl">
    <button onClick={() => go({ id: null })} className="text-sm text-zinc-500 hover:text-white">← Engines</button>
    <div className="flex flex-wrap items-start justify-between gap-3"><div className="flex flex-wrap items-center gap-3"><h1 className="text-xl font-semibold">{e.name}</h1><EngineBadges e={e} /></div><EngineActions e={e} /></div>
    <p className="text-sm text-zinc-400">{e.tests.running} running · {e.tests.queued} queued · {e.tests.total} tests · owners {e.owners.join(", ")}</p>
    <div className="grid md:grid-cols-2 gap-4"><Panel title="Repository"><Repo e={e} /></Panel><Panel title="Recent tests" right={<button className="normal-case text-sky-300">all →</button>}><Recent e={e} /></Panel></div>
    <Panel title="Build profiles" right={<button className="normal-case text-sky-300">+ Add profile</button>}><Profiles e={e} /></Panel>
    <Panel title="Networks" right={<AddFile what="Network" />}><Networks e={e} /></Panel>
    <Panel title="Default test settings"><Defaults e={e} /></Panel>
    <Panel title="Presets" right={<button className="normal-case text-sky-300">+ Add Preset</button>}><Presets e={e} /></Panel>
    <Panel title="Owners"><Owners e={e} /></Panel>
  </div>;
}

// ------------------------------------------------------------------ B: Tabs + Files
function VariantB({ id, onImport }: { id: string | null; onImport: () => void }) {
  const [tab, setTab] = useState("Overview");
  const view = new URLSearchParams(location.search).get("view");
  if (view === "files") return <FilesPage />;
  const e = byName(id) ?? ENGINES[0];
  const tabs = ["Overview", "Build", "Networks", "Defaults & Presets", "Access"];
  return <div className="grid lg:grid-cols-[260px_1fr] gap-4 items-start">
    <aside className="rounded-lg border border-zinc-800 bg-zinc-900/50 lg:sticky lg:top-16">
      <div className="p-3 border-b border-zinc-800 flex justify-between items-center"><h1 className="font-semibold">Engines</h1><button onClick={onImport} className="text-xs text-sky-300">Import</button></div>
      {ENGINES.map((x) => <button key={x.name} onClick={() => go({ id: x.name })} className={`w-full text-left px-3 py-2 text-sm border-b border-zinc-800/60 last:border-0 ${x.name === e.name ? "bg-zinc-800" : "hover:bg-zinc-800/50"} ${x.archived ? "text-zinc-500" : ""}`}>
        <div className="flex justify-between"><span className="font-medium">{x.name}</span><span className="text-xs text-zinc-500 num">{x.tests.running ? `${x.tests.running} running` : x.archived ? "archived" : ""}</span></div>
        <div className="text-xs text-zinc-500 truncate">{x.repo}</div>{(x.credential === "needed" || x.networks.some((n) => n.missing)) && <div className="mt-1"><EngineBadges e={x} /></div>}
      </button>)}
      <div className="p-3"><Btn primary>Register Engine</Btn></div>
    </aside>
    <div className="space-y-4 min-w-0">
      <div className="flex flex-wrap items-start justify-between gap-3"><div className="flex items-center gap-3"><h2 className="text-xl font-semibold">{e.name}</h2><EngineBadges e={e} /></div><EngineActions e={e} /></div>
      <div className="flex gap-1 text-sm border-b border-zinc-800">{tabs.map((t) => <button key={t} onClick={() => setTab(t)} className={`px-3 py-1.5 -mb-px border-b-2 ${tab === t ? "border-sky-400 text-white" : "border-transparent text-zinc-400 hover:text-white"}`}>{t}</button>)}</div>
      {tab === "Overview" && <div className="grid md:grid-cols-2 gap-4"><Panel title="Repository"><Repo e={e} /></Panel><Panel title="Recent tests"><Recent e={e} /></Panel>
        <Panel title="At a glance"><KV rows={[["Tests", `${e.tests.running} running · ${e.tests.queued} queued · ${e.tests.total} total`], ["Default profile", e.profiles.find((p) => p.isDefault)?.name ?? "–"], ["Default Network", e.networks.find((n) => n.isDefault)?.name ?? "–"], ["Presets", e.presets.map((p) => p.name).join(", ") || "–"]]} /></Panel></div>}
      {tab === "Build" && <Panel title="Build profiles" right={<button className="normal-case text-sky-300">+ Add profile</button>}><Profiles e={e} /></Panel>}
      {tab === "Networks" && <Panel title="Networks" right={<span className="normal-case flex gap-3"><AddFile what="Network" /><button onClick={() => go({ view: "files" })} className="text-zinc-400">all files →</button></span>}><Networks e={e} /></Panel>}
      {tab === "Defaults & Presets" && <div className="grid xl:grid-cols-2 gap-4"><Panel title="Defaults"><Defaults e={e} /></Panel><Panel title="Presets"><Presets e={e} /></Panel></div>}
      {tab === "Access" && <div className="grid md:grid-cols-2 gap-4"><Panel title="Owners"><Owners e={e} /></Panel><Panel title="Read credential"><Repo e={e} /></Panel></div>}
    </div>
  </div>;
}

function FilesPage() {
  const [t, setT] = useState<"books" | "networks">("books");
  return <div className="space-y-4">
    <div className="flex items-center justify-between"><h1 className="text-xl font-semibold">Files</h1><span className="text-xs text-zinc-500">2 GB worker cache · 512 MB per file · stored by SHA-256</span></div>
    <div className="flex gap-1 text-sm">{(["books", "networks"] as const).map((k) => <button key={k} onClick={() => setT(k)} className={`px-2.5 py-1 rounded ${t === k ? "bg-zinc-700" : "text-zinc-400"}`}>{k === "books" ? `Books (${BOOKS.length})` : `Networks (${ENGINES.reduce((a, e) => a + e.networks.length, 0)})`}</button>)}</div>
    {t === "books" ? <Panel title="Books, shared by every Engine" right={<AddFile what="Book" />}><BooksTable /></Panel> :
      <Panel title="Networks, by Engine">{ENGINES.filter((e) => e.networks.length).map((e) => <div key={e.name} className="mb-4"><Networks e={e} engineCol /></div>)}</Panel>}
  </div>;
}

// ------------------------------------------------------------------ C: Defaults sheet
function VariantC({ id, onImport }: { id: string | null; onImport: () => void }) {
  const view = new URLSearchParams(location.search).get("view");
  if (view === "settings") return <SettingsBooks />;
  const e = byName(id);
  if (e) return <EngineSheet e={e} />;
  return <div className="space-y-4">
    <div className="flex items-center justify-between"><h1 className="text-xl font-semibold">Engines</h1><div className="flex gap-2"><Btn onClick={onImport}>Import Engine</Btn><Btn primary>Register Engine</Btn></div></div>
    <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-3">
      {ENGINES.map((x) => <button key={x.name} onClick={() => go({ id: x.name })} className={`text-left rounded-lg border border-zinc-800 bg-zinc-900/50 p-4 space-y-3 hover:border-zinc-600 ${x.archived ? "opacity-50" : ""}`}>
        <div className="flex items-start justify-between gap-2"><div><div className="text-lg font-semibold">{x.name}</div><div className="font-mono text-xs text-zinc-500">{x.repo}</div></div><EngineBadges e={x} /></div>
        <div className="flex gap-4 text-sm num"><span><b>{x.tests.running}</b> running</span><span><b>{x.tests.queued}</b> queued</span><span className="text-zinc-500">{x.tests.total} total</span></div>
        <Recent e={x} />
        <div className="text-xs text-zinc-500">Owners: {x.owners.join(", ")} · Presets: {x.presets.map((p) => p.name).join(", ") || "none"}</div>
      </button>)}
    </div>
  </div>;
}

function Line({ k, v, src, edit = true }: { k: string; v: ReactNode; src?: string; edit?: boolean }) {
  return <div className="flex items-baseline gap-2 group"><span className="text-zinc-500 w-52 shrink-0">{k}</span><span className={edit ? "cursor-text group-hover:underline decoration-dotted" : ""}>{v}</span>{src && <SourceTag s={src} />}</div>;
}
function Group({ title, right, children }: { title: string; right?: ReactNode; children: ReactNode }) {
  return <div className="py-3 border-b border-zinc-800 last:border-0"><div className="flex justify-between text-xs uppercase tracking-wider text-sky-300/80 mb-1.5"><span># {title}</span><span className="normal-case tracking-normal">{right}</span></div>{children}</div>;
}

function EngineSheet({ e }: { e: Engine }) {
  return <div className="space-y-4 max-w-4xl">
    <button onClick={() => go({ id: null })} className="text-sm text-zinc-500 hover:text-white">← Engines</button>
    <div className="flex flex-wrap items-start justify-between gap-3"><div className="flex items-center gap-3"><h1 className="text-xl font-semibold">{e.name}</h1><EngineBadges e={e} /></div><EngineActions e={e} /></div>
    <div className="grid md:grid-cols-[1fr_260px] gap-4 items-start">
      <div className="rounded-lg border border-zinc-800 bg-zinc-900 px-4 font-mono text-sm leading-7">
        <Group title="Repository"><Line k="repo" v={e.repo} /><Line k="credential" v={e.credential === "needed" ? <span className="text-rose-300">needed</span> : e.credential} />{e.forks.map((f) => <Line key={f.user} k={`fork · ${f.user}`} v={f.url} />)}</Group>
        {e.profiles.map((p) => <Group key={p.name} title={`Build profile: ${p.name}${p.isDefault ? " (default)" : ""}`} right={<button className="text-xs text-sky-300">duplicate</button>}>
          <Line k="build" v={`cd ${p.dir} && ${p.makeArgs}`} /><Line k="compilers" v={p.compilers.join(" → ")} /><Line k="requires" v={`${p.os.join("/")} · ${p.cpu.join(" ")}`} />
          <Line k="network variable" v={p.networkVar ?? "none"} /><Line k="reference nps" v={p.refNps.toLocaleString()} /><Line k="bench check" v={p.benchCheck ? "on" : "off"} />
        </Group>)}
        <Group title="Networks" right={<AddFile what="" />}>{e.networks.length ? e.networks.map((n) => <Line key={n.sha} k={n.isDefault ? `${n.name} ★` : n.name} edit={false} v={<>{short(n.sha)} · {n.size}{n.missing && <span className="text-amber-300"> · File missing</span>}</>} />) : <span className="text-zinc-500">none</span>}</Group>
        {TYPES.map((t) => <Group key={t} title={`Defaults: ${t}`}>{e.defaults[t].length ? e.defaults[t].map((d) => <Line key={d.key} k={d.key.toLowerCase()} v={d.value} src={d.source === "Engine" ? e.name : "Instance"} />) : <span className="text-zinc-500">all from Instance</span>}</Group>)}
        {e.presets.map((p) => <Group key={p.name} title={`Preset: ${p.name} (${p.type})`}>{p.values.map((v) => { const [k, val] = v.split("="); return <Line key={k} k={k} v={val} src={p.name} />; })}</Group>)}
        <Group title="Owners" right={<button className="text-xs text-sky-300">+ co-owner</button>}><Line k="owners" v={e.owners.join(", ")} /></Group>
      </div>
      <aside className="space-y-4 md:sticky md:top-16">
        <Panel title="Recent tests"><Recent e={e} /></Panel>
        <Panel title="Jump to"><ul className="text-sm space-y-1 text-sky-300"><li>Repository</li>{e.profiles.map((p) => <li key={p.name}>Build: {p.name}</li>)}<li>Networks</li><li>Defaults</li><li>Presets</li><li>Owners</li></ul></Panel>
        <p className="text-xs text-zinc-500">Same layout as the Export file. Click any value to edit; ★ marks the default Network.</p>
      </aside>
    </div>
  </div>;
}

function SettingsBooks() {
  return <div className="grid md:grid-cols-[200px_1fr] gap-4">
    <nav className="text-sm space-y-1">{["General", "Test defaults", "Books", "Accounts", "Worker tokens", "Webhooks", "Public view", "Storage"].map((s) => <div key={s} className={`px-2 py-1 rounded ${s === "Books" ? "bg-zinc-800 text-white" : "text-zinc-400"}`}>{s}</div>)}</nav>
    <div className="space-y-3"><div className="flex justify-between items-center"><h1 className="text-xl font-semibold">Settings › Books</h1><AddFile what="Book" /></div>
      <Panel><BooksTable /></Panel><p className="text-xs text-zinc-500">Admins only in this variant. Engine Networks stay on each Engine page.</p></div>
  </div>;
}
