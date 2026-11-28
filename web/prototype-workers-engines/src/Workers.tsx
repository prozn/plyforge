// PROTOTYPE, throwaway. Three structurally different Workers pages, switched by ?variant=.
// A "Table + page": one dense table split by state (like the dashboard), each row opens a full Report-style worker page.
// B "Split by owner": master list grouped by owner and worker token on the left, the selected worker in tabs on the right.
// C "Fleet board": problems strip first, then a tile per worker with its core map; details slide in from the right.
import { useState, type ReactNode } from "react";
import { WORKERS, type Worker, fmtNps, SERVER_VERSION } from "./data";
import { Badge, Btn, CoreMap, KV, Panel, Spark, StateBadge, WorkerBadges, go, weekly } from "./shared";

export const WORKER_NAMES = { A: "Table + page", B: "Split by owner", C: "Fleet board" };
const ME = "prozn";
const byId = (id: string | null) => WORKERS.find((w) => w.id === id);

export function WorkersView({ variant, id }: { variant: string; id: string | null }) {
  if (variant === "B") return <VariantB id={id} />;
  if (variant === "C") return <VariantC id={id} />;
  const w = byId(id);
  return w ? <WorkerPage w={w} /> : <VariantA />;
}

// ------------------------------------------------------------------ shared worker detail blocks
function Totals() {
  const live = WORKERS.filter((w) => w.state !== "offline");
  const playing = WORKERS.filter((w) => w.state === "playing");
  return <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm num text-zinc-400">
    <span><b className="text-white">{playing.length}</b> playing / <b className="text-white">{live.length}</b> connected</span>
    <span><b className="text-white">{playing.reduce((a, w) => a + w.threads, 0)}</b> threads busy</span>
    <span><b className="text-white">{WORKERS.filter((w) => w.blocks.length).length}</b> with blocks</span>
    <span><b className="text-white">{WORKERS.filter((w) => w.versionFlag).length}</b> out of date (server {SERVER_VERSION})</span>
  </div>;
}

function DisabledBanner({ w }: { w: Worker }) {
  if (!w.disabled) return null;
  return <div className="rounded-lg border border-rose-800/70 bg-rose-950/40 p-3 text-sm flex items-start justify-between gap-3">
    <div><b className="text-rose-300">Disabled</b> by {w.disabled.by} on {w.disabled.when}: “{w.disabled.reason}”. It gets no work and polls slowly until re-enabled.</div>
    <Btn>Re-enable</Btn>
  </div>;
}

function BlocksTable({ w }: { w: Worker }) {
  if (!w.blocks.length) return <p className="text-sm text-zinc-500">Not blocked in any test.</p>;
  return <table className="w-full text-sm"><tbody>
    {w.blocks.map((b) => <tr key={b.test} className="border-t border-zinc-800/60 first:border-0">
      <td className="py-1.5"><button onClick={() => go({ view: "tests" })} className="text-sky-300 hover:underline">{b.testLabel}</button></td>
      <td className="text-rose-300">{b.reason}</td><td className="text-zinc-400 font-mono text-xs">{b.detail}</td><td className="text-zinc-500">{b.since}</td>
      <td className="text-right whitespace-nowrap"><button className="text-sky-300 hover:underline mr-3">Retry</button>{b.reason === "Build failing" && <button className="text-sky-300 hover:underline">Build log</button>}</td>
    </tr>)}
  </tbody></table>;
}

function Capabilities({ w }: { w: Worker }) {
  return <KV rows={[
    ["OS", w.os], ["CPU", w.cpu], ["Memory", `${w.memoryGb} GB`], ["Syzygy", w.syzygy ?? <span className="text-zinc-500">none</span>],
    ["Compilers", <span className="font-mono text-xs">{w.compilers.join(" · ")}</span>], ["CPU flags", <span className="font-mono text-xs">{w.flags.join(" ")}</span>],
    ["Version", <>{w.version} {w.versionFlag && <Badge tone={w.versionFlag === "Needs upgrade" ? "red" : "amber"}>{w.versionFlag}</Badge>} <span className="text-zinc-500 text-xs">server {SERVER_VERSION}</span></>],
  ]} />;
}

function CoreLayout({ w }: { w: Worker }) {
  const min = Math.min(...w.slotNps), max = Math.max(...w.slotNps);
  return <div className="space-y-3">
    <div className="flex items-start gap-4"><CoreMap w={w} size={12} /><div className="text-sm space-y-1">
      <div>{w.coreUse}</div><div className="text-zinc-500 text-xs">CPUs in use: <span className="font-mono">{w.cpuList}</span></div>
      <div className="flex gap-1 flex-wrap">{w.badges.map((b) => <Badge key={b} tone="amber">{b}</Badge>)}</div>
      <div className="text-xs text-zinc-500">{w.coreClasses.map((c) => `${c.name}: ${c.inUse}/${c.count}`).join(" · ")}</div>
    </div></div>
    <div>
      <div className="text-xs text-zinc-500 mb-1">Bench NPS per slot (mean {fmtNps(w.nps)}, spread {(((max - min) / max) * 100).toFixed(0)}%)</div>
      <div className="flex items-end gap-[2px] h-14">{w.slotNps.slice(0, 64).map((n, i) => <div key={i} title={`slot ${i}: ${n.toLocaleString()}`} className={`flex-1 min-w-[3px] rounded-t ${n < max * 0.9 ? "bg-amber-400" : "bg-sky-500/70"}`} style={{ height: `${(n / max) * 100}%` }} />)}</div>
    </div>
  </div>;
}

function BatchHistory({ w, n = 8 }: { w: Worker; n?: number }) {
  if (!w.batches.length) return <p className="text-sm text-zinc-500">No batches yet.</p>;
  return <table className="w-full text-sm num">
    <thead className="text-left text-xs text-zinc-500"><tr><th className="font-normal py-1">Batch</th><th className="font-normal">Test</th><th className="font-normal text-right">Pairs</th><th className="font-normal pl-4">Result</th><th className="font-normal text-right">When</th></tr></thead>
    <tbody>{w.batches.slice(0, n).map((b) => <tr key={b.id} className="border-t border-zinc-800/60">
      <td className="py-1 font-mono text-xs text-zinc-400">{b.id}</td><td className="text-sky-300">{b.testLabel}</td><td className="text-right">{b.pairs}</td>
      <td className={`pl-4 ${b.status === "expired" ? "text-amber-400" : b.status === "running" ? "text-emerald-400" : ""}`}>{b.status === "expired" ? "lease expired, pairs returned" : b.result}</td>
      <td className="text-right text-zinc-500">{b.when}</td>
    </tr>)}</tbody>
  </table>;
}

function Contribution({ w, seed }: { w: Worker; seed: number }) {
  return <div className="flex flex-wrap items-end gap-6 text-sm num">
    <div><div className="text-xs text-zinc-500">Games, all time</div><div className="text-xl font-semibold">{w.games.total.toLocaleString()}</div></div>
    <div><div className="text-xs text-zinc-500">Last 7 days</div><div className="text-lg">{w.games.d7.toLocaleString()}</div></div>
    <div><div className="text-xs text-zinc-500">Last 30 days</div><div className="text-lg">{w.games.d30.toLocaleString()}</div></div>
    <div><div className="text-xs text-zinc-500">CPU-hours</div><div className="text-lg">{w.cpuHours.toLocaleString()}</div></div>
    <div><div className="text-xs text-zinc-500">Games per day, 14 days</div><Spark ys={weekly(w, seed)} w={160} h={30} /></div>
  </div>;
}

function WorkerActions({ w }: { w: Worker }) {
  return <div className="flex gap-2">{w.disabled ? <Btn>Re-enable</Btn> : <Btn danger>Disable…</Btn>}<Btn>Retry all blocks</Btn></div>;
}

function Identity({ w }: { w: Worker }) {
  return <KV rows={[["Worker ID", <span className="font-mono">{w.id}</span>], ["Owner", w.owner], ["Worker token", w.token], ["First seen", w.firstSeen], ["Last seen", w.lastSeen]]} />;
}

// ------------------------------------------------------------------ A: Table + page
const SECTIONS: [Worker["state"], string][] = [["playing", "Playing"], ["idle", "Idle"], ["disabled", "Disabled"], ["offline", "Offline"]];

function VariantA() {
  const [mine, setMine] = useState(false);
  const [showOffline, setShowOffline] = useState(false);
  const list = WORKERS.filter((w) => !mine || w.owner === ME);
  return <div className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-xl font-semibold">Workers</h1>
      <div className="flex items-center gap-3 text-sm">
        <label className="flex items-center gap-1.5"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} />Mine</label>
        <Btn onClick={() => go({ view: "settings" })}>Worker tokens</Btn><Btn primary>Connect a worker</Btn>
      </div>
    </div>
    <Totals />
    <div className="overflow-x-auto rounded-lg border border-zinc-800">
      <table className="w-full text-sm num min-w-[1100px]">
        <thead className="text-left text-xs text-zinc-500 bg-zinc-900"><tr>
          {["Worker", "Owner · token", "Current test", "CPU", "Cores", "Threads", "Bench NPS", "Version", "Games 7d", "Last seen"].map((h) => <th key={h} className="font-normal px-2 py-1.5">{h}</th>)}
        </tr></thead>
        {SECTIONS.map(([s, label]) => {
          const rows = list.filter((w) => w.state === s);
          if (!rows.length) return null;
          const collapsed = s === "offline" && !showOffline;
          return <tbody key={s}>
            <tr><td colSpan={10} className="px-2 pt-3 pb-1 text-xs uppercase tracking-wider text-zinc-400 bg-zinc-950">
              {label} ({rows.length}) {s === "offline" && <button onClick={() => setShowOffline(!showOffline)} className="normal-case text-sky-300 ml-2">{collapsed ? "show" : "hide"}</button>}
            </td></tr>
            {!collapsed && rows.map((w) => <tr key={w.id} onClick={() => go({ view: "workers", id: w.id })} className="border-t border-zinc-800/60 hover:bg-zinc-900 cursor-pointer align-top">
              <td className="px-2 py-1.5"><div className="font-medium">{w.host}</div><div className="font-mono text-[11px] text-zinc-500">{w.id}</div></td>
              <td className="px-2 py-1.5">{w.owner}<div className="text-xs text-zinc-500">{w.token}</div></td>
              <td className="px-2 py-1.5">{w.currentTest ? <span className="text-sky-300">{w.currentTest.label}</span> : <span className="text-zinc-500">–</span>}<div className="mt-0.5"><WorkerBadges w={w} compact /></div></td>
              <td className="px-2 py-1.5 text-zinc-300">{w.cpu}<div className="text-xs text-zinc-500">{w.os}</div></td>
              <td className="px-2 py-1.5 whitespace-nowrap">{w.coreUse}</td>
              <td className="px-2 py-1.5 text-right">{w.threads}</td>
              <td className="px-2 py-1.5 text-right">{fmtNps(w.nps)}</td>
              <td className={`px-2 py-1.5 ${w.versionFlag ? "text-amber-300" : "text-zinc-400"}`}>{w.version}</td>
              <td className="px-2 py-1.5 text-right">{w.games.d7.toLocaleString()}</td>
              <td className="px-2 py-1.5 text-zinc-400 whitespace-nowrap">{w.lastSeen}</td>
            </tr>)}
          </tbody>;
        })}
      </table>
    </div>
  </div>;
}

function WorkerPage({ w }: { w: Worker }) {
  return <div className="space-y-4 max-w-5xl">
    <button onClick={() => go({ id: null })} className="text-sm text-zinc-500 hover:text-white">← Workers</button>
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-xl font-semibold">{w.host}</h1><span className="font-mono text-sm text-zinc-500">{w.id}</span><StateBadge s={w.state} /><WorkerBadges w={w} />
      </div>
      <WorkerActions w={w} />
    </div>
    <p className="text-sm text-zinc-400">{w.owner} · token “{w.token}” · {w.cpu} · {w.coreUse} · {w.currentTest ? <>playing <span className="text-sky-300">{w.currentTest.label}</span></> : w.state} · last seen {w.lastSeen}</p>
    <DisabledBanner w={w} />
    <Panel title={`Blocks (${w.blocks.length})`}><BlocksTable w={w} /></Panel>
    <div className="grid md:grid-cols-2 gap-4">
      <Panel title="Capabilities"><Capabilities w={w} /></Panel>
      <Panel title="Core layout"><CoreLayout w={w} /></Panel>
    </div>
    <Panel title="Contribution"><Contribution w={w} seed={1} /></Panel>
    <Panel title="Batch history" right={<button className="normal-case text-sky-300">all batches →</button>}><BatchHistory w={w} /></Panel>
  </div>;
}

// ------------------------------------------------------------------ B: Split by owner
function VariantB({ id }: { id: string | null }) {
  const sel = byId(id) ?? WORKERS[0];
  const [tab, setTab] = useState<"overview" | "caps" | "batches">("overview");
  const owners = [ME, ...[...new Set(WORKERS.map((w) => w.owner))].filter((o) => o !== ME)];
  return <div className="grid lg:grid-cols-[360px_1fr] gap-4 items-start">
    <aside className="rounded-lg border border-zinc-800 bg-zinc-900/50 lg:sticky lg:top-16 max-h-[calc(100vh-6rem)] overflow-y-auto">
      <div className="p-3 border-b border-zinc-800 space-y-2">
        <div className="flex items-center justify-between"><h1 className="font-semibold">Workers</h1><Btn primary>Connect</Btn></div>
        <input placeholder="Filter by host, CPU, test…" className="w-full rounded bg-zinc-950 border border-zinc-800 px-2 py-1 text-sm" />
        <Totals />
      </div>
      {owners.map((o) => {
        const ws = WORKERS.filter((w) => w.owner === o);
        const tokens = [...new Set(ws.map((w) => w.token))];
        return <div key={o} className="border-b border-zinc-800 last:border-0">
          <div className="px-3 pt-2 text-xs uppercase tracking-wider text-zinc-400 flex justify-between"><span>{o === ME ? "My workers" : o}</span><span className="normal-case">{ws.reduce((a, w) => a + w.games.d7, 0).toLocaleString()} games 7d</span></div>
          {tokens.map((t) => <div key={t}>
            <div className="px-3 pt-1 text-[11px] text-zinc-600">token: {t}</div>
            {ws.filter((w) => w.token === t).map((w) => <button key={w.id} onClick={() => go({ id: w.id })}
              className={`w-full text-left px-3 py-1.5 flex items-center gap-2 text-sm ${sel.id === w.id ? "bg-zinc-800" : "hover:bg-zinc-800/50"}`}>
              <span className={`size-2 rounded-full shrink-0 ${w.state === "playing" ? "bg-emerald-400" : w.state === "disabled" ? "bg-rose-500" : w.state === "idle" ? "bg-zinc-400" : "bg-zinc-700"}`} />
              <span className="flex-1 min-w-0"><span className={w.state === "offline" ? "text-zinc-500" : ""}>{w.host}</span><span className="block text-xs text-zinc-500 truncate">{w.currentTest?.label ?? w.state} · {w.coreUse}</span></span>
              {(w.blocks.length > 0 || w.versionFlag || w.badges.length > 0 || w.disabled) && <span className="size-4 rounded-full bg-amber-500/20 text-amber-300 text-[10px] grid place-items-center" title="has warnings">!</span>}
            </button>)}
          </div>)}
        </div>;
      })}
    </aside>
    <div className="space-y-4 min-w-0">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div><div className="flex flex-wrap items-center gap-3"><h2 className="text-xl font-semibold">{sel.host}</h2><StateBadge s={sel.state} /><WorkerBadges w={sel} /></div>
          <p className="text-sm text-zinc-500 mt-1"><span className="font-mono">{sel.id}</span> · {sel.owner} · token “{sel.token}”</p></div>
        <WorkerActions w={sel} />
      </div>
      <DisabledBanner w={sel} />
      <div className="flex gap-1 text-sm border-b border-zinc-800">
        {([["overview", "Overview"], ["caps", "Capabilities & cores"], ["batches", "Batches"]] as const).map(([k, l]) => <button key={k} onClick={() => setTab(k)} className={`px-3 py-1.5 -mb-px border-b-2 ${tab === k ? "border-sky-400 text-white" : "border-transparent text-zinc-400 hover:text-white"}`}>{l}</button>)}
      </div>
      {tab === "overview" && <>
        <div className="grid sm:grid-cols-4 gap-3">
          {([["Now", sel.currentTest?.label ?? sel.state], ["Bench NPS", fmtNps(sel.nps)], ["Scale factor", `${sel.factor.toFixed(2)}×`], ["Last seen", sel.lastSeen]] as [string, ReactNode][]).map(([k, v]) =>
            <div key={k} className="rounded-lg border border-zinc-800 bg-zinc-900/60 p-3"><div className="text-xs text-zinc-500">{k}</div><div className="text-lg font-semibold mt-1 truncate">{v}</div></div>)}
        </div>
        <Panel title={`Blocks (${sel.blocks.length})`}><BlocksTable w={sel} /></Panel>
        <Panel title="Contribution"><Contribution w={sel} seed={2} /></Panel>
      </>}
      {tab === "caps" && <div className="grid md:grid-cols-2 gap-4"><Panel title="Capabilities"><Capabilities w={sel} /></Panel><Panel title="Core layout"><CoreLayout w={sel} /></Panel><Panel title="Identity"><Identity w={sel} /></Panel></div>}
      {tab === "batches" && <Panel title="Batch history"><BatchHistory w={sel} n={20} /></Panel>}
    </div>
  </div>;
}

// ------------------------------------------------------------------ C: Fleet board
function problems(w: Worker): { tone: "red" | "amber"; text: string }[] {
  const out: { tone: "red" | "amber"; text: string }[] = [];
  if (w.disabled) out.push({ tone: "red", text: `Disabled: ${w.disabled.reason}` });
  for (const b of w.blocks) out.push({ tone: "red", text: `${b.reason} in ${b.testLabel}` });
  if (w.versionFlag) out.push({ tone: w.versionFlag === "Needs upgrade" ? "red" : "amber", text: `${w.versionFlag} (${w.version})` });
  for (const b of w.badges) out.push({ tone: "amber", text: b });
  if (w.factor > 3) out.push({ tone: "amber", text: `Too slow (${w.factor.toFixed(1)}×)` });
  return out;
}

function VariantC({ id }: { id: string | null }) {
  const sel = byId(id);
  const [mine, setMine] = useState(false);
  const list = WORKERS.filter((w) => !mine || w.owner === ME);
  const flagged = list.filter((w) => problems(w).length);
  return <div className="space-y-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-xl font-semibold">Workers</h1>
      <div className="flex gap-3 items-center text-sm"><div className="flex rounded border border-zinc-700 overflow-hidden">{["All", "Mine"].map((x) => <button key={x} onClick={() => setMine(x === "Mine")} className={`px-2.5 py-1 ${mine === (x === "Mine") ? "bg-zinc-700" : ""}`}>{x}</button>)}</div><Btn primary>Connect a worker</Btn></div>
    </div>
    <Totals />
    {flagged.length > 0 && <Panel title={`Needs attention (${flagged.length})`}>
      <ul className="divide-y divide-zinc-800/60">{flagged.map((w) => <li key={w.id} className="flex flex-wrap items-center gap-3 py-1.5 text-sm">
        <button onClick={() => go({ id: w.id })} className="font-medium w-32 text-left hover:underline">{w.host}</button><span className="text-zinc-500 w-20">{w.owner}</span>
        <span className="flex flex-wrap gap-1 flex-1">{problems(w).map((p) => <Badge key={p.text} tone={p.tone}>{p.text}</Badge>)}</span>
        {w.blocks.length > 0 && <button className="text-sky-300 text-xs">Retry</button>}
      </li>)}</ul>
    </Panel>}
    <div className="grid sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3">
      {list.map((w, i) => <button key={w.id} onClick={() => go({ id: w.id })} className={`text-left rounded-lg border bg-zinc-900/50 p-3 space-y-2 hover:border-zinc-600 border-l-4 ${
        w.state === "playing" ? "border-zinc-800 border-l-emerald-500" : w.state === "disabled" ? "border-zinc-800 border-l-rose-500" : w.state === "idle" ? "border-zinc-800 border-l-zinc-500" : "border-zinc-800 border-l-zinc-800 opacity-60"}`}>
        <div className="flex items-start justify-between gap-2"><div><div className="font-semibold">{w.host}</div><div className="text-xs text-zinc-500">{w.owner} · {w.cpu}</div></div><StateBadge s={w.state} /></div>
        <CoreMap w={w} size={7} />
        <div className="text-xs text-zinc-400">{w.coreUse} · {fmtNps(w.nps)} NPS · {w.factor.toFixed(2)}×</div>
        <div className="text-sm truncate">{w.currentTest ? <span className="text-sky-300">▶ {w.currentTest.label}</span> : <span className="text-zinc-500">{w.state === "offline" ? `offline since ${w.lastSeen}` : "waiting for work"}</span>}</div>
        <div className="flex items-center justify-between"><Spark ys={weekly(w, i)} w={90} h={16} /><span className="text-xs text-zinc-500 num">{w.games.d7.toLocaleString()} / 7d</span></div>
        {problems(w).length > 0 && <div className="text-xs text-amber-300">⚠ {problems(w).length} issue{problems(w).length > 1 ? "s" : ""}</div>}
      </button>)}
    </div>
    {sel && <Drawer onClose={() => go({ id: null })}>
      <div className="flex items-start justify-between gap-3"><div><div className="flex items-center gap-2"><h2 className="text-lg font-semibold">{sel.host}</h2><StateBadge s={sel.state} /></div><p className="text-xs text-zinc-500 font-mono">{sel.id}</p></div><WorkerActions w={sel} /></div>
      <DisabledBanner w={sel} />
      {problems(sel).length > 0 && <div className="flex flex-wrap gap-1">{problems(sel).map((p) => <Badge key={p.text} tone={p.tone}>{p.text}</Badge>)}</div>}
      <Panel title="Blocks"><BlocksTable w={sel} /></Panel>
      <Panel title="Core layout"><CoreLayout w={sel} /></Panel>
      <Panel title="Contribution"><Contribution w={sel} seed={3} /></Panel>
      <Panel title="Capabilities"><Capabilities w={sel} /><div className="mt-2"><Identity w={sel} /></div></Panel>
      <Panel title="Recent batches"><BatchHistory w={sel} n={5} /></Panel>
    </Drawer>}
  </div>;
}

export function Drawer({ children, onClose }: { children: ReactNode; onClose: () => void }) {
  return <div className="fixed inset-0 z-40 flex justify-end">
    <div className="absolute inset-0 bg-black/50" onClick={onClose} />
    <div className="relative w-full max-w-2xl h-full overflow-y-auto bg-zinc-950 border-l border-zinc-800 p-4 space-y-4 pb-24">
      <button onClick={onClose} className="text-sm text-zinc-500 hover:text-white">✕ Close</button>{children}
    </div>
  </div>;
}
