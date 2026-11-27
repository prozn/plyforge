// PROTOTYPE, throwaway. Three structurally different live test pages, switched by ?variant=.
// A "Report": one long top-down column, Fishtest-style text stats block, then charts, then tables.
// B "Cockpit": stat tiles across the top, one big tabbed chart, a sticky side rail of workers + live feed.
// C "Verdict": a plain-language headline first, small multiples, then problems as callouts and workers as tiles.
import { useState } from "react";
import { LLR_BOUND, type Test, pairs, stats } from "./sim";
import {
  Chart, Panel, StateBadge, ProblemBadge, LlrBar, ProgressBar, Switcher, color, spsaNormalised, statusTone, fmtElo, eta, games, progressOf,
} from "./shared";

const NAMES = { A: "Report", B: "Cockpit", C: "Verdict" };

export function TestPage({ t, variant }: { t: Test; variant: string }) {
  return <>
    {variant === "A" && <VariantA t={t} />}
    {variant === "B" && <VariantB t={t} />}
    {variant === "C" && <VariantC t={t} />}
    <Switcher variants={["A", "B", "C"]} names={NAMES} current={variant} />
  </>;
}

// ---------------------------------------------------------------- shared pieces for this page
function Title({ t }: { t: Test }) {
  return <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
    <span className="text-zinc-500 text-sm">{t.engine} · #{t.id} · {t.type}</span>
    <h1 className="text-xl font-semibold"><span className="text-sky-300">{t.dev}</span> <span className="text-zinc-500">vs</span> {t.base}</h1>
    <StateBadge t={t} /><ProblemBadge t={t} />
  </div>;
}

function Actions() {
  return <div className="flex gap-2 text-sm">
    {["Pause", "Clone", "Edit priority", "Cancel"].map((a) => <button key={a} className="rounded border border-zinc-700 px-2.5 py-1 hover:bg-zinc-800">{a}</button>)}
  </div>;
}

function ConfigTable({ t, cols = 2 }: { t: Test; cols?: number }) {
  const rows: [string, string][] = [
    ["Dev", `${t.dev} @ ${t.devCommit}`], ["Base", `${t.base} @ ${t.baseCommit}`], ["Build profile", "release"],
    ["Time control", `${t.tc} (scaled to Reference NPS 1,250,000)`], ["Threads / Hash", `${t.threads} / ${t.hash} MB`], ["Book", t.book],
    ["Network", "nn-5af11540bbfe (default)"], ["Syzygy", "not required"], ["Priority / throughput", `${t.priority} / ${t.throughput}`],
    ...(t.bounds ? [["SPRT bounds", `[${t.bounds[0]}, ${t.bounds[1]}] nElo, α=β=0.05`] as [string, string]] : []),
    ...(t.targetPairs ? [["Target", `${(t.targetPairs * 2).toLocaleString()} games`] as [string, string]] : []),
    ...(t.iterations ? [["Iterations", `${t.iterations.toLocaleString()} pairs, α=0.602 γ=0.101 A=${(t.iterations * 0.1).toFixed(0)}`] as [string, string]] : []),
    ["Author", t.author], ["Created", `${t.createdMinAgo} min ago`],
  ];
  return <dl className={`grid gap-x-6 gap-y-1 text-sm ${cols === 2 ? "sm:grid-cols-2" : ""}`}>
    {rows.map(([k, v]) => <div key={k} className="flex gap-3 border-b border-zinc-800/60 py-1"><dt className="w-40 shrink-0 text-zinc-500">{k}</dt><dd className="truncate">{v}</dd></div>)}
  </dl>;
}

function WorkersTable({ t }: { t: Test }) {
  return <table className="w-full text-sm num">
    <thead className="text-left text-xs text-zinc-500"><tr>
      <th className="py-1 font-normal">Worker</th><th className="font-normal">Owner</th><th className="font-normal">CPU</th><th className="font-normal text-right">Threads</th>
      <th className="font-normal text-right">NPS factor</th><th className="font-normal text-right">Pairs</th><th className="font-normal pl-4">Status</th><th className="font-normal text-right">Last report</th>
    </tr></thead>
    <tbody>{t.workers.map((w) => <tr key={w.id} className="border-t border-zinc-800/60">
      <td className="py-1 font-mono text-xs">{w.id}</td><td>{w.owner}</td><td className="text-zinc-400">{w.cpu}</td><td className="text-right">{w.threads}</td>
      <td className={`text-right ${w.factor > 3 ? "text-amber-400" : ""}`}>{w.factor.toFixed(2)}×</td><td className="text-right">{w.pairs}</td>
      <td className={`pl-4 ${statusTone[w.status]}`}>{w.status}{w.detail && <span className="text-zinc-500"> · {w.detail}</span>}</td>
      <td className="text-right text-zinc-400">{w.status === "playing" ? `${w.lastSeen}s ago` : "–"}</td>
    </tr>)}</tbody>
  </table>;
}

function Endings({ t }: { t: Test }) {
  const e = t.ends;
  const tot = e.normal || 1;
  return <div className="flex flex-wrap gap-x-5 gap-y-1 text-sm num">
    <span>Normal <b>{(e.normal - e.timeForfeit - e.crash).toLocaleString()}</b></span>
    <span className={e.timeForfeit / tot > 0.05 ? "text-rose-400" : ""}>Time forfeits <b>{e.timeForfeit}</b> <span className="text-zinc-500">({((e.timeForfeit / tot) * 100).toFixed(2)}%)</span></span>
    <span>Crashes <b>{e.crash}</b></span><span>Illegal moves <b>{e.illegal}</b></span><span>Disconnects <b>{e.disconnect}</b></span>
  </div>;
}

function PentaBars({ t, h = 90 }: { t: Test; h?: number }) {
  const p = t.penta; const max = Math.max(...p, 1);
  const labels = ["0", "½", "1", "1½", "2"];
  return <div className="flex items-end gap-2" style={{ height: h + 20 }}>
    {p.map((v, i) => <div key={i} className="flex-1 flex flex-col items-center gap-1">
      <span className="text-[10px] text-zinc-400 num">{v}</span>
      <div className="w-full rounded-t bg-gradient-to-t from-sky-700 to-sky-400" style={{ height: (v / max) * h }} />
      <span className="text-[10px] text-zinc-500">{labels[i]}</span>
    </div>)}
  </div>;
}

function MainChart({ t, height = 280 }: { t: Test; height?: number }) {
  if (t.type === "SPRT") return <Chart data={t.llrHistory} series={[{ label: "LLR", color: "#34d399", width: 2 }]} height={height}
    yRange={[-LLR_BOUND * 1.08, LLR_BOUND * 1.08]} hlines={[{ y: LLR_BOUND, color: "#34d39988" }, { y: -LLR_BOUND, color: "#fb718588" }, { y: 0, color: "#52525b" }]} />;
  if (t.type === "SPSA") return <Chart data={spsaNormalised(t)} xLabel="iterations (pairs)" series={(t.params ?? []).map((p, i) => ({ label: p.name, color: color(i) }))} height={height} />;
  return <EloChart t={t} height={height} />;
}

function EloChart({ t, height = 220 }: { t: Test; height?: number }) {
  return <Chart data={t.eloHistory} height={height} series={[
    { label: "Elo", color: "#60a5fa", width: 2 }, { label: "95% low", color: "#60a5fa55", dash: [4, 4] }, { label: "95% high", color: "#60a5fa55", dash: [4, 4] },
  ]} hlines={[{ y: 0, color: "#52525b" }]} />;
}

function SpsaTable({ t }: { t: Test }) {
  return <table className="w-full text-sm num">
    <thead className="text-left text-xs text-zinc-500"><tr><th className="py-1 font-normal">Parameter</th><th className="font-normal text-right">Start</th><th className="font-normal text-right">Current</th><th className="font-normal text-right">Δ</th><th className="font-normal text-right">Min</th><th className="font-normal text-right">Max</th><th className="font-normal text-right">c_end</th></tr></thead>
    <tbody>{(t.params ?? []).map((p, i) => <tr key={p.name} className="border-t border-zinc-800/60">
      <td className="py-1"><span className="inline-block size-2 rounded-full mr-2" style={{ background: color(i) }} />{p.name}</td>
      <td className="text-right text-zinc-400">{p.start}</td><td className="text-right font-semibold">{p.value.toFixed(2)}</td>
      <td className={`text-right ${p.value >= p.start ? "text-emerald-400" : "text-rose-400"}`}>{p.value >= p.start ? "+" : ""}{(p.value - p.start).toFixed(2)}</td>
      <td className="text-right text-zinc-500">{p.min}</td><td className="text-right text-zinc-500">{p.max}</td><td className="text-right text-zinc-500">{p.c}</td>
    </tr>)}</tbody>
  </table>;
}

// ---------------------------------------------------------------- A: Report
function resultsText(t: Test) {
  const s = stats(t.penta); const n = pairs(t.penta);
  const lines = [`${t.engine} #${t.id} ${t.type}: ${t.dev} vs ${t.base}`];
  if (t.type === "SPRT") lines.push(`LLR: ${(t.llr ?? 0).toFixed(2)} (${-LLR_BOUND}, ${LLR_BOUND}) <${t.bounds![0].toFixed(2)}, ${t.bounds![1].toFixed(2)}>`);
  lines.push(`Games: ${n * 2}  Ptnml(0-2): ${t.penta.join(", ")}`);
  if (t.type !== "SPSA") lines.push(`Elo: ${fmtElo(t)} (95%)  nElo: ${s.nElo.toFixed(2)}`);
  lines.push(`TC: ${t.tc}  Threads: ${t.threads}  Hash: ${t.hash}`, `https://plyforge.example/tests/${t.id}`);
  return lines.join("\n");
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return <button onClick={() => { navigator.clipboard?.writeText(text); setDone(true); setTimeout(() => setDone(false), 1500); }}
    title={text} className="absolute top-2 right-2 rounded border border-zinc-700 bg-zinc-800/80 px-2 py-0.5 text-xs text-zinc-300 hover:bg-zinc-700">
    {done ? "Copied" : "Copy"}
  </button>;
}

function VariantA({ t }: { t: Test }) {
  const s = stats(t.penta); const n = pairs(t.penta);
  const p = t.penta;
  return <div className="space-y-5 max-w-5xl">
    <div className="flex flex-wrap items-start justify-between gap-3"><Title t={t} /><Actions /></div>
    <div className="grid md:grid-cols-[1fr_300px] gap-4">
      <div className="relative">
        <CopyButton text={resultsText(t)} />
    <pre className="h-full rounded-lg border border-zinc-800 bg-zinc-900 p-4 text-sm leading-6 num overflow-x-auto">
      {t.type === "SPRT" && <>LLR: <b className={(t.llr ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"}>{(t.llr ?? 0).toFixed(2)}</b> ({-LLR_BOUND}, {LLR_BOUND}) [{t.bounds![0].toFixed(2)}, {t.bounds![1].toFixed(2)}]{"\n"}</>}
      {t.type === "Fixed-games" && <>Progress: {n}/{t.targetPairs} pairs{"\n"}</>}
      {t.type === "SPSA" && <>Iterations: {n.toLocaleString()}/{t.iterations?.toLocaleString()}{"\n"}</>}
      Games: {(n * 2).toLocaleString()}  Pairs: {n.toLocaleString()}{"\n"}
      Ptnml(0-2): {p.join(", ")}{"\n"}
      {t.type !== "SPSA" && <>Elo: <b>{fmtElo(t)}</b> (95%)  nElo: {s.nElo.toFixed(2)}{"\n"}</>}
      ETA: {eta(t)}  ·  Workers: {t.workers.filter((w) => w.status === "playing").length} playing, {t.workers.filter((w) => w.status !== "playing").length} blocked
    </pre>
      </div>
      <Panel title="Pentanomial (pair score)"><PentaBars t={t} h={110} /></Panel>
    </div>
    <Panel title={t.type === "SPRT" ? "LLR" : t.type === "SPSA" ? "Parameters (normalised: (value − start) / c)" : "Elo"}><MainChart t={t} /></Panel>
    {t.type === "SPSA" && <Panel title="Parameters"><SpsaTable t={t} /></Panel>}
    {t.type === "SPRT" && <Panel title="Elo over time"><EloChart t={t} /></Panel>}
    <Panel title={`Workers (${t.workers.length})`}><WorkersTable t={t} /></Panel>
    <Panel title="Game endings"><Endings t={t} /></Panel>
    <Panel title="Configuration"><ConfigTable t={t} /></Panel>
    {t.benchExpected && <p className="text-xs text-zinc-500">Expected bench: Dev {t.benchExpected}, Base 2790344</p>}
  </div>;
}

// ---------------------------------------------------------------- B: Cockpit
function VariantB({ t }: { t: Test }) {
  const [tab, setTab] = useState<"main" | "elo" | "penta">("main");
  const n = pairs(t.penta);
  const playing = t.workers.filter((w) => w.status === "playing");
  const blocked = t.workers.filter((w) => w.status !== "playing");
  const tiles: { k: string; v: React.ReactNode; sub?: React.ReactNode }[] = [];
  if (t.type === "SPRT") tiles.push({ k: "LLR", v: <span className={(t.llr ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}>{(t.llr ?? 0).toFixed(2)}</span>, sub: <LlrBar llr={t.llr ?? 0} className="mt-2" /> });
  if (t.type === "Fixed-games") tiles.push({ k: "Progress", v: `${Math.round(progressOf(t) * 100)}%`, sub: <ProgressBar frac={progressOf(t)} className="mt-2" /> });
  if (t.type === "SPSA") tiles.push({ k: "Iteration", v: `${n.toLocaleString()}`, sub: <><ProgressBar frac={progressOf(t)} className="mt-2" /><div className="text-xs text-zinc-500 mt-1">of {t.iterations?.toLocaleString()}</div></> });
  if (t.type !== "SPSA") tiles.push({ k: "Elo (95%)", v: fmtElo(t), sub: <span className="text-xs text-zinc-500">nElo {stats(t.penta).nElo.toFixed(2)}{t.bounds && ` · bounds [${t.bounds.join(", ")}]`}</span> });
  tiles.push({ k: "Games", v: games(t), sub: <span className="text-xs text-zinc-500 num">{t.penta.join(" · ")}</span> });
  tiles.push({ k: "ETA", v: eta(t), sub: <span className="text-xs text-zinc-500">at {(t.pairRate * 120).toFixed(0)} games/min</span> });
  tiles.push({ k: "Workers", v: <>{playing.length}<span className="text-zinc-500 text-base"> / {t.workers.length}</span></>, sub: blocked.length ? <span className="text-xs text-rose-400">{blocked.length} blocked</span> : <span className="text-xs text-zinc-500">all healthy</span> });

  const tabs = t.type === "SPSA" ? [["main", "Parameters"]] as const : t.type === "SPRT" ? [["main", "LLR"], ["elo", "Elo"], ["penta", "Pentanomial"]] as const : [["main", "Elo"], ["penta", "Pentanomial"]] as const;
  return <div className="space-y-4">
    <div className="flex flex-wrap items-start justify-between gap-3"><Title t={t} /><Actions /></div>
    <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
      {tiles.map((x) => <div key={x.k} className="rounded-lg border border-zinc-800 bg-zinc-900/60 p-3">
        <div className="text-xs uppercase tracking-wider text-zinc-500">{x.k}</div><div className="text-2xl font-semibold num mt-1">{x.v}</div>{x.sub}
      </div>)}
    </div>
    <div className="grid lg:grid-cols-[1fr_340px] gap-4 items-start">
      <div className="space-y-4">
        <Panel title={<div className="flex gap-1 normal-case tracking-normal">{tabs.map(([k, l]) => <button key={k} onClick={() => setTab(k)} className={`px-2 py-0.5 rounded ${tab === k ? "bg-zinc-700 text-white" : "hover:text-white"}`}>{l}</button>)}</div>}>
          {tab === "main" && <MainChart t={t} height={380} />}
          {tab === "elo" && <EloChart t={t} height={380} />}
          {tab === "penta" && <PentaBars t={t} h={340} />}
        </Panel>
        {t.type === "SPSA" && <Panel title="Parameters"><SpsaTable t={t} /></Panel>}
        <details className="rounded-lg border border-zinc-800 bg-zinc-900/50 group"><summary className="cursor-pointer px-3 py-2 text-xs uppercase tracking-wider text-zinc-400">Configuration</summary><div className="p-3"><ConfigTable t={t} /></div></details>
        <Panel title="Game endings"><Endings t={t} /></Panel>
      </div>
      <aside className="space-y-4 lg:sticky lg:top-16">
        <Panel title="Workers" right={<span className="normal-case">{playing.length} playing</span>}>
          <ul className="space-y-1.5 text-sm">
            {[...blocked, ...playing].map((w) => <li key={w.id} className="flex items-center gap-2">
              <span className={`size-2 rounded-full ${w.status === "playing" ? "bg-emerald-400" : w.status === "too slow" ? "bg-amber-400" : "bg-rose-400"}`} />
              <span className="font-mono text-xs truncate flex-1" title={w.detail}>{w.id}</span>
              {w.status === "playing" ? <span className="text-xs text-zinc-500 num">{w.threads}t · {w.factor.toFixed(2)}× · {w.pairs}p</span> : <span className={`text-xs ${statusTone[w.status]}`}>{w.status} <button className="underline text-zinc-400">retry</button></span>}
            </li>)}
          </ul>
        </Panel>
        <Panel title="Live feed"><ul className="space-y-1 text-xs max-h-72 overflow-y-auto">
          {t.events.map((e, i) => <li key={i} className={e.tone === "bad" ? "text-rose-400" : e.tone === "warn" ? "text-amber-400" : e.tone === "good" ? "text-emerald-400" : "text-zinc-400"}>
            <span className="text-zinc-600 num">{new Date(e.t).toLocaleTimeString()}</span> {e.text}</li>)}
        </ul></Panel>
      </aside>
    </div>
  </div>;
}

// ---------------------------------------------------------------- C: Verdict
function headline(t: Test) {
  const s = stats(t.penta);
  const e = `${s.elo >= 0 ? "+" : ""}${s.elo.toFixed(1)} ± ${((s.hi - s.lo) / 2).toFixed(1)} Elo`;
  if (t.state === "passed") return { big: "Passed.", small: `${t.dev} is better than ${t.base}: ${e}.`, tone: "text-emerald-300" };
  if (t.state === "failed") return { big: "Failed.", small: `${t.dev} did not show a gain over ${t.base}: ${e}.`, tone: "text-rose-300" };
  if (t.type === "SPRT") {
    const llr = t.llr ?? 0; const pct = Math.round((Math.abs(llr) / LLR_BOUND) * 100);
    return { big: llr >= 0 ? `Leaning pass, ${pct}% of the way.` : `Leaning fail, ${pct}% of the way.`, small: `${e} so far. About ${eta(t)} to a verdict at the current pace.`, tone: llr >= 0 ? "text-emerald-300" : "text-rose-300" };
  }
  if (t.type === "SPSA") return { big: `Tuning, ${Math.round(progressOf(t) * 100)}% done.`, small: `${pairs(t.penta).toLocaleString()} of ${t.iterations?.toLocaleString()} iterations. About ${eta(t)} left.`, tone: "text-sky-300" };
  return { big: `${e}`, small: `${Math.round(progressOf(t) * 100)}% of ${(t.targetPairs! * 2).toLocaleString()} games played. About ${eta(t)} left.`, tone: "text-sky-300" };
}

function VariantC({ t }: { t: Test }) {
  const h = headline(t);
  const blocked = t.workers.filter((w) => w.status !== "playing");
  return <div className="space-y-6 max-w-6xl mx-auto">
    <div className="flex items-center justify-between"><span className="text-sm text-zinc-500">{t.engine} · #{t.id} · {t.type} · {t.dev} vs {t.base} · {t.tc}</span><Actions /></div>
    <div className="grid md:grid-cols-[1fr_auto] gap-6 items-center">
      <div>
        <div className={`text-4xl font-semibold tracking-tight ${h.tone}`}>{h.big}</div>
        <div className="text-lg text-zinc-300 mt-2">{h.small}</div>
        <div className="mt-3 flex gap-2"><StateBadge t={t} /><ProblemBadge t={t} /></div>
      </div>
      {t.type === "SPRT" ? <VerticalGauge llr={t.llr ?? 0} /> : <Ring frac={progressOf(t)} />}
    </div>

    {blocked.length > 0 && <div className="space-y-2">
      {blocked.map((w) => <div key={w.id} className={`flex items-center gap-3 rounded-lg border px-3 py-2 text-sm ${w.status === "too slow" ? "border-amber-500/30 bg-amber-500/5" : "border-rose-500/30 bg-rose-500/5"}`}>
        <span className={`font-medium ${statusTone[w.status]}`}>{w.status}</span><span className="font-mono text-xs">{w.id}</span><span className="text-zinc-400">({w.owner})</span>
        <span className="text-zinc-500 flex-1 truncate">{w.detail}</span>
        {w.status !== "too slow" && <button className="rounded border border-zinc-700 px-2 py-0.5 text-xs hover:bg-zinc-800">Retry</button>}
        {w.status === "build failing" && <button className="rounded border border-zinc-700 px-2 py-0.5 text-xs hover:bg-zinc-800">Build log</button>}
      </div>)}
    </div>}

    {t.type === "SPSA" ? <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
      {(t.params ?? []).map((p, i) => <Panel key={p.name} title={p.name} right={<span className="normal-case num">{p.start} → <b className="text-white">{p.value.toFixed(2)}</b></span>}>
        <Chart data={[t.paramHistory.map((r) => r[0]), t.paramHistory.map((r) => r[i + 1])]} series={[{ label: p.name, color: color(i), width: 2 }]} height={140} hlines={[{ y: p.start, color: "#52525b" }]} xLabel="" />
      </Panel>)}
    </div> : <div className="grid md:grid-cols-3 gap-3">
      {t.type === "SPRT" && <Panel title="LLR"><MainChart t={t} height={180} /></Panel>}
      <Panel title="Elo with 95% interval"><EloChart t={t} height={180} /></Panel>
      <Panel title="Pentanomial"><PentaBars t={t} h={150} /></Panel>
    </div>}

    <div>
      <div className="text-xs uppercase tracking-wider text-zinc-500 mb-2">Workers on this test</div>
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
        {t.workers.map((w) => <div key={w.id} className={`rounded-md border p-2 text-xs ${w.status === "playing" ? "border-zinc-800 bg-zinc-900/60" : "border-rose-500/30 bg-rose-500/5"}`}>
          <div className="font-mono truncate">{w.id}</div>
          <div className="text-zinc-500">{w.owner} · {w.cpu}</div>
          <div className="flex justify-between mt-1 num"><span>{w.threads}t · {w.factor.toFixed(2)}×</span><span className={statusTone[w.status]}>{w.status === "playing" ? `${w.pairs} pairs` : w.status}</span></div>
        </div>)}
      </div>
    </div>
    <details className="text-sm"><summary className="cursor-pointer text-zinc-400">Configuration, game endings and raw counts</summary>
      <div className="mt-3 space-y-3"><ConfigTable t={t} /><Endings t={t} /><div className="num text-zinc-400">Pentanomial: {t.penta.join(", ")} · Games: {games(t)}</div></div>
    </details>
  </div>;
}

function VerticalGauge({ llr }: { llr: number }) {
  const pct = ((llr + LLR_BOUND) / (2 * LLR_BOUND)) * 100;
  return <div className="flex items-stretch gap-2 h-36">
    <div className="relative w-4 rounded-full bg-gradient-to-t from-rose-500/40 via-zinc-800 to-emerald-500/40">
      <div className="absolute left-1/2 -translate-x-1/2 -translate-y-1/2 size-5 rounded-full bg-white ring-4 ring-zinc-950 transition-all" style={{ bottom: `calc(${pct}% - 10px)`, top: "auto" }} />
    </div>
    <div className="flex flex-col justify-between text-xs text-zinc-500 num"><span>pass {LLR_BOUND}</span><span className="text-white text-base font-semibold">{llr.toFixed(2)}</span><span>fail {-LLR_BOUND}</span></div>
  </div>;
}

function Ring({ frac }: { frac: number }) {
  const r = 52, c = 2 * Math.PI * r;
  return <svg width={130} height={130} className="-rotate-90">
    <circle cx={65} cy={65} r={r} stroke="#27272a" strokeWidth={12} fill="none" />
    <circle cx={65} cy={65} r={r} stroke="#38bdf8" strokeWidth={12} fill="none" strokeDasharray={c} strokeDashoffset={c * (1 - Math.min(1, frac))} strokeLinecap="round" />
    <text x={65} y={72} textAnchor="middle" className="rotate-90 origin-center fill-white text-xl font-semibold">{Math.round(frac * 100)}%</text>
  </svg>;
}
