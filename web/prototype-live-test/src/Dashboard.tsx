// PROTOTYPE, throwaway. Three structurally different test dashboards, switched by ?variant=.
// A "Table": one dense sortable-looking table, sectioned by state, inline LLR/progress bars + sparklines.
// B "Board": kanban columns Queued / Running / Finished with chart cards.
// C "Pulse": instance pulse strip + "needs attention", then tests grouped by engine as one-line tickers.
import { LLR_BOUND, type Test } from "./sim";
import { LlrBar, ProgressBar, ProblemBadge, Sparkline, StateBadge, Switcher, eta, fmtElo, games, openTest, progressOf, Panel } from "./shared";

const NAMES = { A: "Table", B: "Board", C: "Pulse" };

export function Dashboard({ tests, variant }: { tests: Test[]; variant: string }) {
  return <>
    {variant === "A" && <VariantA tests={tests} />}
    {variant === "B" && <VariantB tests={tests} />}
    {variant === "C" && <VariantC tests={tests} />}
    <Switcher variants={["A", "B", "C"]} names={NAMES} current={variant} />
  </>;
}

const active = (t: Test) => t.state === "running" || t.state === "paused";
const done = (t: Test) => ["passed", "failed", "finished", "cancelled"].includes(t.state);

function Progress({ t, className = "w-28" }: { t: Test; className?: string }) {
  if (t.type === "SPRT") return <div className={className}><LlrBar llr={t.llr ?? 0} /><div className="text-[10px] text-zinc-500 num mt-0.5">LLR {(t.llr ?? 0).toFixed(2)} / ±{LLR_BOUND}</div></div>;
  return <div className={className}><ProgressBar frac={progressOf(t)} /><div className="text-[10px] text-zinc-500 num mt-0.5">{Math.round(progressOf(t) * 100)}% of {t.type === "SPSA" ? `${t.iterations?.toLocaleString()} it.` : `${(t.targetPairs! * 2).toLocaleString()} g`}</div></div>;
}

// ---------------------------------------------------------------- A: Table
function VariantA({ tests }: { tests: Test[] }) {
  const groups: [string, Test[]][] = [
    ["Running", tests.filter((t) => t.state === "running")],
    ["Paused", tests.filter((t) => t.state === "paused")],
    ["Queued", tests.filter((t) => t.state === "queued")],
    ["Finished", tests.filter(done)],
  ];
  return <div className="space-y-4">
    <PulseStrip tests={tests} />
    <div className="flex items-center gap-3">
      <h1 className="text-lg font-semibold">Tests</h1>
      <input placeholder="Filter: engine, author, branch…" className="ml-auto w-72 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-sm" />
      <button className="rounded bg-sky-600 px-3 py-1 text-sm font-medium">New test</button>
    </div>
    <table className="w-full text-sm num">
      <thead className="text-left text-xs text-zinc-500"><tr>
        <th className="font-normal py-1">#</th><th className="font-normal">State</th><th className="font-normal">Engine</th><th className="font-normal">Dev vs Base</th><th className="font-normal">Type · TC</th>
        <th className="font-normal">Progress</th><th className="font-normal">Trend</th><th className="font-normal text-right">Elo (95%)</th><th className="font-normal text-right">Games</th><th className="font-normal text-right">ETA</th><th className="font-normal text-right pr-4">Workers</th><th className="font-normal">Author</th>
      </tr></thead>
      {groups.filter(([, g]) => g.length).map(([name, g]) => <tbody key={name}>
        <tr><td colSpan={12} className="pt-4 pb-1 text-xs uppercase tracking-wider text-zinc-400">{name} <span className="text-zinc-600">{g.length}</span></td></tr>
        {g.map((t) => <tr key={t.id} onClick={() => openTest(t.id)} className="border-t border-zinc-800/60 hover:bg-zinc-900 cursor-pointer">
          <td className="py-1.5 text-zinc-500">{t.id}</td>
          <td><div className="flex gap-1"><StateBadge t={t} /><ProblemBadge t={t} /></div></td>
          <td>{t.engine}</td>
          <td><span className="text-sky-300">{t.dev}</span> <span className="text-zinc-600">vs</span> {t.base}</td>
          <td className="text-zinc-400">{t.type} · {t.tc}{t.bounds && <span className="text-zinc-600"> [{t.bounds.join(", ")}]</span>}</td>
          <td>{t.state !== "queued" && <Progress t={t} />}</td>
          <td>{t.type === "SPRT" && t.state !== "queued" && <Sparkline ys={t.llrHistory[1]} bounds={[-LLR_BOUND, LLR_BOUND]} />}</td>
          <td className="text-right">{t.type === "SPSA" ? "–" : fmtElo(t)}</td>
          <td className="text-right">{games(t)}</td>
          <td className="text-right">{eta(t)}</td>
          <td className="text-right pr-4">{t.state === "running" ? t.workers.filter((w) => w.status === "playing").length : "–"}</td>
          <td className="text-zinc-400">{t.author}</td>
        </tr>)}
      </tbody>)}
    </table>
  </div>;
}

// ---------------------------------------------------------------- B: Board
function Card({ t }: { t: Test }) {
  return <button onClick={() => openTest(t.id)} className="w-full text-left rounded-lg border border-zinc-800 bg-zinc-900/70 p-3 hover:border-zinc-600 space-y-2">
    <div className="flex items-center gap-2 text-xs text-zinc-500"><span>{t.engine} · #{t.id} · {t.type}</span><span className="ml-auto"><StateBadge t={t} /></span></div>
    <div className="font-medium"><span className="text-sky-300">{t.dev}</span> <span className="text-zinc-600">vs</span> {t.base}</div>
    {t.state !== "queued" && <>
      {t.type === "SPRT" ? <Sparkline ys={t.llrHistory[1]} w={260} h={40} bounds={[-LLR_BOUND, LLR_BOUND]} /> : <ProgressBar frac={progressOf(t)} />}
      <div className="flex justify-between text-xs num text-zinc-400">
        <span>{t.type === "SPRT" ? `LLR ${(t.llr ?? 0).toFixed(2)}` : `${Math.round(progressOf(t) * 100)}%`}</span>
        {t.type !== "SPSA" && <span>{fmtElo(t)}</span>}
        <span>{games(t)} g</span>
        {active(t) && <span>ETA {eta(t)}</span>}
      </div>
    </>}
    {t.state === "queued" && <div className="text-xs text-zinc-500">{t.tc} · priority {t.priority} · waiting for a worker</div>}
    <ProblemBadge t={t} />
  </button>;
}

function VariantB({ tests }: { tests: Test[] }) {
  const cols: [string, Test[]][] = [
    ["Queued", tests.filter((t) => t.state === "queued")],
    ["Running", tests.filter(active)],
    ["Finished", tests.filter(done)],
  ];
  return <div className="grid md:grid-cols-[1fr_1.4fr_1fr] gap-4 items-start">
    {cols.map(([name, g]) => <div key={name} className="space-y-2">
      <div className="flex items-center justify-between text-xs uppercase tracking-wider text-zinc-400 px-1"><span>{name} <span className="text-zinc-600">{g.length}</span></span>{name === "Queued" && <button className="normal-case text-sky-400">+ New test</button>}</div>
      {g.map((t) => <Card key={t.id} t={t} />)}
    </div>)}
  </div>;
}

// ---------------------------------------------------------------- C: Pulse
function PulseStrip({ tests }: { tests: Test[] }) {
  const running = tests.filter((t) => t.state === "running");
  const ws = running.flatMap((t) => t.workers);
  const gpm = running.reduce((a, t) => a + t.pairRate * 120, 0);
  return <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
    {[["Workers playing", ws.filter((w) => w.status === "playing").length], ["Threads busy", ws.filter((w) => w.status === "playing").reduce((a, w) => a + w.threads, 0)], ["Games / min", Math.round(gpm)], ["Tests running", running.length]].map(([k, v]) =>
      <div key={k} className="rounded-lg border border-zinc-800 p-3"><div className="text-xs text-zinc-500">{k}</div><div className="text-2xl font-semibold num">{v}</div></div>)}
  </div>;
}

function VariantC({ tests }: { tests: Test[] }) {
  const running = tests.filter((t) => t.state === "running");
  const attention = tests.filter((t) => t.workers.some((w) => w.status !== "playing") && !done(t));
  const recent = tests.filter(done).slice(0, 5);
  const engines = [...new Set(tests.map((t) => t.engine))];
  return <div className="space-y-5">
    <PulseStrip tests={tests} />
    <div className="grid lg:grid-cols-[1fr_320px] gap-5 items-start">
      <div className="space-y-5">
        {engines.map((e) => {
          const g = tests.filter((t) => t.engine === e && !done(t));
          if (!g.length) return null;
          return <div key={e}>
            <div className="text-sm font-semibold mb-1">{e}</div>
            <div className="divide-y divide-zinc-800/70 rounded-lg border border-zinc-800">
              {g.map((t) => <button key={t.id} onClick={() => openTest(t.id)} className="w-full flex items-center gap-4 px-3 py-2 text-sm hover:bg-zinc-900 text-left">
                <span className={`w-16 text-right text-lg font-semibold num ${t.type === "SPRT" ? ((t.llr ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300") : "text-sky-300"}`}>
                  {t.state === "queued" ? "–" : t.type === "SPRT" ? (t.llr ?? 0).toFixed(2) : `${Math.round(progressOf(t) * 100)}%`}
                </span>
                <span className="flex-1 min-w-0 truncate"><span className="text-sky-300">{t.dev}</span> <span className="text-zinc-600">vs</span> {t.base} <span className="text-zinc-500">· {t.type} {t.tc} · {t.author}</span></span>
                {t.state !== "running" && <StateBadge t={t} />}<ProblemBadge t={t} />
                <span className="w-28 text-right text-zinc-400 num">{t.type === "SPSA" || t.state === "queued" ? "" : fmtElo(t)}</span>
                <span className="w-16 text-right text-zinc-500 num">{t.state === "queued" ? "queued" : eta(t)}</span>
              </button>)}
            </div>
          </div>;
        })}
      </div>
      <aside className="space-y-4">
        <Panel title="Needs attention">{attention.length ? <ul className="space-y-2 text-sm">{attention.map((t) => <li key={t.id}>
          <button onClick={() => openTest(t.id)} className="text-left hover:underline">#{t.id} {t.dev}</button>
          <ul className="text-xs text-rose-300/90 ml-3">{t.workers.filter((w) => w.status !== "playing").map((w) => <li key={w.id}>{w.id}: {w.status}</li>)}</ul>
        </li>)}</ul> : <span className="text-sm text-zinc-500">Nothing.</span>}</Panel>
        <Panel title="Recently finished"><ul className="space-y-1.5 text-sm">{recent.map((t) => <li key={t.id} className="flex items-center gap-2">
          <StateBadge t={t} /><button onClick={() => openTest(t.id)} className="truncate flex-1 text-left hover:underline">{t.dev}</button><span className="text-xs text-zinc-500 num">{fmtElo(t)}</span>
        </li>)}</ul></Panel>
        <div className="text-xs text-zinc-600">Updates live over SSE.</div>
      </aside>
    </div>
  </div>;
}
