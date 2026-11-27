// PROTOTYPE, throwaway. In-memory fake instance with a ticking "live" feed.
// Stats are rough approximations of the real pentanomial maths; only the shape matters here.
import { useEffect, useState } from "react";

export type Penta = [number, number, number, number, number]; // LL, LD/DL, DD/WL, WD, WW (pair score 0..1)
export type WorkerStatus = "playing" | "build failing" | "bench mismatch" | "too slow" | "time forfeits" | "idle";

export interface TestWorker {
  id: string;
  owner: string;
  cpu: string;
  threads: number;
  concurrency: number;
  factor: number; // Reference NPS / measured
  pairs: number;
  status: WorkerStatus;
  lastSeen: number; // seconds ago
  detail?: string;
}

export interface SpsaParam {
  name: string;
  start: number;
  min: number;
  max: number;
  c: number;
  value: number;
  target: number; // hidden "true optimum" for the sim
}

export interface Ends { normal: number; timeForfeit: number; crash: number; illegal: number; disconnect: number }

export interface Test {
  id: number;
  type: "SPRT" | "Fixed-games" | "SPSA";
  engine: string;
  dev: string;
  base: string;
  devCommit: string;
  baseCommit: string;
  author: string;
  tc: string;
  threads: number;
  hash: number;
  book: string;
  state: "running" | "queued" | "paused" | "passed" | "failed" | "finished" | "cancelled";
  priority: number;
  throughput: number;
  createdMinAgo: number;
  // SPRT
  bounds?: [number, number]; // nElo
  llr?: number;
  llrHistory: [number[], number[]]; // pairs, llr
  // Fixed-games
  targetPairs?: number;
  // SPSA
  iterations?: number;
  params?: SpsaParam[];
  paramHistory: number[][]; // [iter, p0, p1, ...]
  penta: Penta;
  eloHistory: [number[], number[], number[], number[]]; // pairs, elo, lo, hi
  trueElo: number;
  ends: Ends;
  workers: TestWorker[];
  pairRate: number; // pairs per second (sim, sped up)
  benchExpected?: number;
  events: { t: number; text: string; tone?: "warn" | "bad" | "good" }[];
}

const rnd = (a: number, b: number) => a + Math.random() * (b - a);

function pentaProbs(elo: number, drawRatio = 0.62): number[] {
  const s = 1 / (1 + Math.pow(10, -elo / 400));
  const d = drawRatio;
  const w = Math.max(0, s - d / 2);
  const l = Math.max(0, 1 - w - d);
  // pair = game1 + game2 (independent), bucket by points 0..2 in halves
  return [l * l, 2 * l * d, d * d + 2 * w * l, 2 * w * d, w * w];
}

function samplePairs(elo: number, n: number): Penta {
  const p = pentaProbs(elo);
  const out: Penta = [0, 0, 0, 0, 0];
  for (let i = 0; i < n; i++) {
    let r = Math.random();
    let k = 0;
    while (k < 4 && r > p[k]) { r -= p[k]; k++; }
    out[k]++;
  }
  return out;
}

export function pairs(p: Penta) { return p[0] + p[1] + p[2] + p[3] + p[4]; }

export function stats(p: Penta) {
  const n = pairs(p);
  if (n < 2) return { n, score: 0.5, elo: 0, lo: 0, hi: 0, nElo: 0, sd: 0 };
  const xs = [0, 0.25, 0.5, 0.75, 1];
  const mu = xs.reduce((a, x, i) => a + x * p[i], 0) / n;
  const v = xs.reduce((a, x, i) => a + (x - mu) ** 2 * p[i], 0) / n;
  const sd = Math.sqrt(v);
  const toElo = (s: number) => -400 * Math.log10(1 / Math.min(Math.max(s, 1e-4), 1 - 1e-4) - 1);
  const se = sd / Math.sqrt(n);
  const nElo = sd > 0 ? ((mu - 0.5) / sd) * (800 / Math.LN10) / Math.SQRT2 : 0;
  return { n, score: mu, elo: toElo(mu), lo: toElo(mu - 1.96 * se), hi: toElo(mu + 1.96 * se), nElo, sd };
}

export function llrOf(p: Penta, bounds: [number, number]) {
  const s = stats(p);
  if (s.n < 2 || s.sd === 0) return 0;
  const C = (800 / Math.LN10) / Math.SQRT2;
  const t = (s.score - 0.5) / s.sd;
  const t0 = bounds[0] / C, t1 = bounds[1] / C;
  return (s.n / 2) * ((t - t0) ** 2 - (t - t1) ** 2);
}

export const LLR_BOUND = 2.944;

export function etaSeconds(t: Test): number | null {
  const n = pairs(t.penta);
  if (t.state !== "running" && t.state !== "paused") return null;
  if (t.type === "SPRT") {
    const llr = t.llr ?? 0;
    const drift = n > 0 ? llr / n : 0;
    if (Math.abs(drift) < 1e-5) return null;
    const remain = drift > 0 ? (LLR_BOUND - llr) / drift : (-LLR_BOUND - llr) / drift;
    return remain / t.pairRate;
  }
  if (t.type === "Fixed-games") return ((t.targetPairs ?? 0) - n) / t.pairRate;
  return (((t.iterations ?? 0) - n) / t.pairRate);
}

export function fmtDur(s: number | null) {
  if (s == null || !isFinite(s) || s < 0) return "–";
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return h < 48 ? `${h}h ${m % 60}m` : `${Math.round(h / 24)}d`;
}

const cpus = ["Ryzen 9 9950X", "Ryzen 7 7840U", "Xeon E5-2690 v4", "Apple M3 Max", "i7-12700K", "EPYC 9554", "Ryzen 5 5600", "i5-8250U"];
const owners = ["ana", "bjorn", "chen", "dmitri", "eve", "farid"];

function mkWorkers(n: number, bad = 0): TestWorker[] {
  const ws: TestWorker[] = [];
  for (let i = 0; i < n; i++) {
    const cpu = cpus[i % cpus.length];
    const threads = [32, 8, 28, 16, 20, 64, 12, 4][i % 8];
    ws.push({
      id: `${cpu.split(" ").pop()!.toLowerCase()}-${(i * 37 + 11).toString(16)}`,
      owner: owners[i % owners.length],
      cpu,
      threads,
      concurrency: threads,
      factor: +rnd(0.6, 2.2).toFixed(2),
      pairs: Math.floor(rnd(20, 900)),
      status: "playing",
      lastSeen: Math.floor(rnd(1, 28)),
    });
  }
  const badKinds: [WorkerStatus, string][] = [
    ["build failing", "g++ 9.4: error: unrecognized '-std=c++20'"],
    ["bench mismatch", "expected 2846118, reported 2851007"],
    ["too slow", "factor 3.4 > limit 3"],
    ["time forfeits", "7.2% time losses"],
  ];
  for (let b = 0; b < bad; b++) {
    const w = ws[ws.length - 1 - b];
    const [s, d] = badKinds[b % badKinds.length];
    w.status = s;
    w.detail = d;
    if (s === "too slow") w.factor = 3.4;
  }
  return ws;
}

function seed(base: Partial<Test> & Pick<Test, "id" | "type" | "engine" | "dev" | "base">, nPairs: number): Test {
  const t: Test = {
    devCommit: Math.random().toString(16).slice(2, 9),
    baseCommit: Math.random().toString(16).slice(2, 9),
    author: owners[base.id % owners.length],
    tc: "8+0.08",
    threads: 1,
    hash: 16,
    book: "UHO_Lichess_4852_v1.epd",
    state: "running",
    priority: 0,
    throughput: 100,
    createdMinAgo: Math.floor(rnd(5, 600)),
    llrHistory: [[], []],
    paramHistory: [],
    penta: [0, 0, 0, 0, 0],
    eloHistory: [[], [], [], []],
    trueElo: 0,
    ends: { normal: 0, timeForfeit: 0, crash: 0, illegal: 0, disconnect: 0 },
    workers: [],
    pairRate: 4,
    events: [],
    ...base,
  };
  // pre-roll history
  const steps = 60;
  if (nPairs > 0) for (let i = 0; i < steps; i++) advance(t, Math.ceil(nPairs / steps), true);
  return t;
}

function advance(t: Test, k: number, silent = false) {
  const add = samplePairs(t.trueElo, k);
  for (let i = 0; i < 5; i++) t.penta[i] += add[i];
  const n = pairs(t.penta);
  const games = k * 2;
  t.ends.normal += games;
  if (Math.random() < 0.08) t.ends.timeForfeit += 1;
  if (Math.random() < 0.01) t.ends.crash += 1;
  const s = stats(t.penta);
  t.eloHistory[0].push(n); t.eloHistory[1].push(s.elo); t.eloHistory[2].push(s.lo); t.eloHistory[3].push(s.hi);
  if (t.type === "SPRT" && t.bounds) {
    t.llr = llrOf(t.penta, t.bounds);
    t.llrHistory[0].push(n); t.llrHistory[1].push(t.llr);
    if (t.llr >= LLR_BOUND) { t.state = "passed"; t.llr = LLR_BOUND; t.events.unshift({ t: Date.now(), text: "SPRT passed: H1 accepted", tone: "good" }); }
    if (t.llr <= -LLR_BOUND) { t.state = "failed"; t.llr = -LLR_BOUND; t.events.unshift({ t: Date.now(), text: "SPRT failed: H0 accepted", tone: "bad" }); }
  }
  if (t.type === "Fixed-games" && t.targetPairs && n >= t.targetPairs) { t.state = "finished"; }
  if (t.type === "SPSA" && t.params) {
    const kk = n;
    for (const p of t.params) {
      const ck = p.c / Math.pow(kk + 1, 0.101);
      const step = (p.target - p.value) * (1 - Math.exp(-k / 4000)) + rnd(-1, 1) * ck * 0.12;
      p.value = Math.min(p.max, Math.max(p.min, p.value + step));
    }
    t.paramHistory.push([kk, ...t.params.map((p) => p.value)]);
    if (t.iterations && n >= t.iterations) t.state = "finished";
  }
  if (!silent) {
    const w = t.workers.filter((w) => w.status === "playing");
    if (w.length) {
      const pick = w[Math.floor(Math.random() * w.length)];
      pick.pairs += k; pick.lastSeen = 0;
      if (Math.random() < 0.35) t.events.unshift({ t: Date.now(), text: `${pick.id} reported ${k} pairs` });
    }
    t.workers.forEach((x) => { if (x.status === "playing") x.lastSeen = Math.min(29, x.lastSeen + 1); });
    t.events = t.events.slice(0, 40);
  }
}

function build(): Test[] {
  const tests: Test[] = [];
  tests.push(seed({ id: 412, type: "SPRT", engine: "Ember", dev: "lmr-tweak-3", base: "main", bounds: [0, 2], trueElo: 2.6, workers: mkWorkers(9, 3), pairRate: 6, benchExpected: 2846118,
    events: [
      { t: Date.now() - 600000, text: "xeon-2690 blocked: bench mismatch (expected 2846118, reported 2851007)", tone: "bad" },
      { t: Date.now() - 900000, text: "i5-8250u refused: too slow (factor 3.4)", tone: "warn" },
      { t: Date.now() - 1200000, text: "m3-max blocked: build failing", tone: "bad" },
    ] }, 9000));
  tests.push(seed({ id: 413, type: "SPRT", engine: "Ember", dev: "history-gravity", base: "main", bounds: [0, 2], trueElo: -1.5, workers: mkWorkers(4), pairRate: 3 }, 6000));
  tests.push(seed({ id: 409, type: "SPRT", engine: "Quill", dev: "nnue-v7", base: "master", bounds: [-1.75, 0.25], trueElo: 0.5, tc: "40+0.4", threads: 1, workers: mkWorkers(3), pairRate: 1, priority: 1 }, 2500));
  tests.push(seed({ id: 410, type: "SPSA", engine: "Ember", dev: "tune-search", base: "tune-search", iterations: 40000, trueElo: 0, workers: mkWorkers(5), pairRate: 8,
    params: [
      { name: "LmrBase", start: 77, min: 30, max: 150, c: 6, value: 77, target: 91 },
      { name: "LmrDiv", start: 236, min: 150, max: 350, c: 12, value: 236, target: 214 },
      { name: "FutMargin", start: 120, min: 50, max: 250, c: 10, value: 120, target: 132 },
      { name: "RfpDepth", start: 8, min: 4, max: 14, c: 1, value: 8, target: 9.3 },
      { name: "NmpBase", start: 3, min: 1, max: 6, c: 0.5, value: 3, target: 3.6 },
      { name: "SeeQuiet", start: -64, min: -150, max: 0, c: 8, value: -64, target: -81 },
    ] }, 15000));
  tests.push(seed({ id: 411, type: "Fixed-games", engine: "Quill", dev: "master", base: "v3.1", targetPairs: 5000, trueElo: 18, workers: mkWorkers(2), pairRate: 2 }, 3100));
  const q1 = seed({ id: 414, type: "SPRT", engine: "Ember", dev: "aspiration-wide", base: "main", bounds: [0, 2], trueElo: 1 }, 0); q1.state = "queued"; tests.push(q1);
  const q2 = seed({ id: 415, type: "SPRT", engine: "Rook&Roll", dev: "movegen-pext", base: "main", bounds: [-1.75, 0.25], trueElo: 0, workers: mkWorkers(1, 1) }, 0); q2.state = "queued"; tests.push(q2);
  const p1 = seed({ id: 405, type: "SPRT", engine: "Quill", dev: "qsearch-check", base: "master", bounds: [0, 2], trueElo: 0.4 }, 3000); p1.state = "paused"; tests.push(p1);
  for (const [id, dev, elo, eng] of [[401, "tt-aging", 4, "Ember"], [402, "singular-ext", -3, "Ember"], [403, "razoring-off", -6, "Quill"], [404, "corrhist", 5, "Ember"], [400, "lazy-smp-fix", 3, "Rook&Roll"]] as const) {
    const t = seed({ id, type: "SPRT", engine: eng, dev, base: "main", bounds: [0, 2], trueElo: elo, createdMinAgo: 600 + id }, 30000);
    if (t.state === "running") t.state = elo > 0 ? "passed" : "failed";
    tests.push(t);
  }
  return tests;
}

const db = build();
let version = 0;
const listeners = new Set<() => void>();

setInterval(() => {
  for (const t of db) if (t.state === "running") advance(t, Math.max(1, Math.round(t.pairRate * rnd(0.5, 1.5))));
  version++;
  listeners.forEach((l) => l());
}, 1000);

export function useInstance() {
  const [, setV] = useState(version);
  useEffect(() => {
    const l = () => setV(version);
    listeners.add(l);
    return () => void listeners.delete(l);
  }, []);
  return db;
}
