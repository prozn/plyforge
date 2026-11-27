// PROTOTYPE, throwaway. Sample instance data and the defaults-stacking logic shared by all variants.
// Stack (from issue "Engine model and per-engine defaults"): instance defaults per test type
//   -> Engine defaults per test type -> named Preset -> form. Empty at a layer = pass the lower value through.
// Assumption this prototype makes visible: test-wide settings come from Dev's Engine (and its Presets);
// per-side settings (Build profile, Network, Threads, Hash, UCI options) come from that side's own Engine.

export type TestType = "SPRT" | "Fixed-games" | "SPSA";
export type Side = "dev" | "base";
export type Layer = "instance" | "engine" | "preset" | "form";
export const LAYER_LABEL: Record<Layer, string> = { instance: "Instance", engine: "Engine", preset: "Preset", form: "This test" };
export const LAYER_TONE: Record<Layer, string> = {
  instance: "bg-zinc-500/15 text-zinc-300 ring-zinc-500/30",
  engine: "bg-sky-500/15 text-sky-300 ring-sky-500/30",
  preset: "bg-violet-500/15 text-violet-300 ring-violet-500/30",
  form: "bg-amber-500/15 text-amber-300 ring-amber-500/40",
};

export interface SettingDef {
  key: string;
  label: string;
  group: "Time & games" | "Statistics" | "SPSA" | "Scheduling" | "Rules" | "Per side";
  side?: true;
  types?: TestType[];
  options?: string[] | ((engineId: string) => string[]);
  hint?: string;
}

export const ENGINES = {
  halcyon: {
    name: "Halcyon", baseRef: "main", referenceNps: 1_240_000,
    profiles: ["Release", "Tuning"], networks: ["hn-2611-b (default)", "hn-2604-a", "hn-2509-c"],
    presets: ["LTC", "SMP", "Non-regression"],
  },
  kestrel: {
    name: "Kestrel", baseRef: "master", referenceNps: 2_100_000,
    profiles: ["Release"], networks: ["(none: HCE)"],
    presets: ["STC"],
  },
} as const;
export type EngineId = keyof typeof ENGINES;

export const SETTINGS: SettingDef[] = [
  { key: "tc", label: "Time control", group: "Time & games", hint: "base+increment seconds, scaled by NPS" },
  { key: "book", label: "Opening book", group: "Time & games", options: ["UHO_Lichess_4852_v1.epd", "8moves_v3.pgn", "Pohl.epd"] },
  { key: "maxGames", label: "Max games", group: "Time & games", types: ["SPRT", "Fixed-games"], hint: "SPRT: cap, blank = none" },
  { key: "elo0", label: "nElo0", group: "Statistics", types: ["SPRT"] },
  { key: "elo1", label: "nElo1", group: "Statistics", types: ["SPRT"] },
  { key: "alpha", label: "α", group: "Statistics", types: ["SPRT"] },
  { key: "beta", label: "β", group: "Statistics", types: ["SPRT"] },
  { key: "iterations", label: "Iterations (pairs)", group: "SPSA", types: ["SPSA"] },
  { key: "pertSize", label: "Pairs per Perturbation", group: "SPSA", types: ["SPSA"] },
  { key: "spsaA", label: "A (fraction of run)", group: "SPSA", types: ["SPSA"] },
  { key: "spsaAlpha", label: "alpha", group: "SPSA", types: ["SPSA"] },
  { key: "spsaGamma", label: "gamma", group: "SPSA", types: ["SPSA"] },
  { key: "priority", label: "Priority", group: "Scheduling" },
  { key: "throughput", label: "Throughput", group: "Scheduling" },
  { key: "scaling", label: "Scaling", group: "Scheduling", options: ["NPS", "None"] },
  { key: "adjudication", label: "Adjudication", group: "Rules", options: ["On", "Off"] },
  { key: "syzygy", label: "Syzygy", group: "Rules", options: ["Not used", "Optional", "Required"] },
  { key: "profile", label: "Build profile", group: "Per side", side: true, options: (e) => [...ENGINES[e as EngineId].profiles] },
  { key: "network", label: "Network", group: "Per side", side: true, options: (e) => [...ENGINES[e as EngineId].networks] },
  { key: "threads", label: "Threads", group: "Per side", side: true },
  { key: "hash", label: "Hash (MB)", group: "Per side", side: true },
  { key: "uci", label: "Other UCI options", group: "Per side", side: true, hint: "Key=Value, comma separated" },
];

type Vals = Record<string, string>;
const INSTANCE: Record<TestType, Vals> = {
  SPRT: { tc: "8+0.08", book: "UHO_Lichess_4852_v1.epd", maxGames: "", elo0: "0", elo1: "2", alpha: "0.05", beta: "0.05", priority: "0", throughput: "1000", scaling: "NPS", adjudication: "On", syzygy: "Optional", threads: "1", hash: "16", uci: "" },
  "Fixed-games": { tc: "8+0.08", book: "UHO_Lichess_4852_v1.epd", maxGames: "20000", priority: "0", throughput: "1000", scaling: "NPS", adjudication: "On", syzygy: "Optional", threads: "1", hash: "16", uci: "" },
  SPSA: { tc: "5+0.05", book: "UHO_Lichess_4852_v1.epd", iterations: "40000", pertSize: "8", spsaA: "0.1", spsaAlpha: "0.602", spsaGamma: "0.101", priority: "0", throughput: "1000", scaling: "NPS", adjudication: "On", syzygy: "Optional", threads: "1", hash: "16", uci: "" },
};
const ENGINE_DEFAULTS: Record<EngineId, Record<TestType, Vals>> = {
  halcyon: {
    SPRT: { tc: "10+0.1", elo1: "3", hash: "32", profile: "Release", network: "hn-2611-b (default)" },
    "Fixed-games": { tc: "10+0.1", hash: "32", profile: "Release", network: "hn-2611-b (default)" },
    SPSA: { hash: "32", profile: "Tuning", network: "hn-2611-b (default)", iterations: "60000" },
  },
  kestrel: {
    SPRT: { book: "8moves_v3.pgn", syzygy: "Not used", profile: "Release", network: "(none: HCE)", uci: "Contempt=0" },
    "Fixed-games": { book: "8moves_v3.pgn", syzygy: "Not used", profile: "Release", network: "(none: HCE)", uci: "Contempt=0" },
    SPSA: { book: "8moves_v3.pgn", profile: "Release", network: "(none: HCE)" },
  },
};
// Presets apply regardless of test type; a value for a setting the type lacks is ignored.
const PRESETS: Record<string, Vals> = {
  LTC: { tc: "40+0.4", hash: "128", elo0: "0.5", elo1: "2.5", throughput: "500" },
  SMP: { tc: "10+0.1", threads: "8", hash: "128", syzygy: "Required" },
  "Non-regression": { elo0: "-3", elo1: "1" },
  STC: { tc: "8+0.08" },
};

export interface FormState {
  type: TestType;
  title: string;
  description: string;
  engine: Record<Side, EngineId>;
  revision: Record<Side, string>; // dev: typed; base: blank = engine's default base ref
  bench: Record<Side, string>; // typed bench; blank = read "Bench:" from the commit message
  preset: string; // "" = none
  overrides: Vals; // key or "dev.key"/"base.key" -> value; missing = not overridden
}

export const initialState = (): FormState => ({
  type: "SPRT", title: "", description: "",
  engine: { dev: "halcyon", base: "halcyon" },
  revision: { dev: "", base: "" },
  bench: { dev: "", base: "" },
  preset: "", overrides: {},
});

export const fieldKey = (def: SettingDef, side?: Side) => (def.side ? `${side}.${def.key}` : def.key);
export const appliesTo = (def: SettingDef, type: TestType) => !def.types || def.types.includes(type);

export interface Resolved { value: string; source: Layer; chain: { layer: Layer; value: string | undefined; name: string }[] }

export function resolve(s: FormState, def: SettingDef, side?: Side): Resolved {
  const eng = def.side ? s.engine[side!] : s.engine.dev;
  const chain: Resolved["chain"] = [
    { layer: "instance", name: "Instance", value: INSTANCE[s.type][def.key] },
    { layer: "engine", name: ENGINES[eng].name, value: ENGINE_DEFAULTS[eng][s.type][def.key] },
    // Preset belongs to Dev's engine; it applies to both sides' per-side settings.
    { layer: "preset", name: s.preset || "no preset", value: s.preset ? PRESETS[s.preset]?.[def.key] : undefined },
    { layer: "form", name: "This test", value: s.overrides[fieldKey(def, side)] },
  ];
  let value = "", source: Layer = "instance";
  for (const c of chain) if (c.value !== undefined && c.value !== "") { value = c.value; source = c.layer; }
  return { value, source, chain };
}

export const optionsFor = (def: SettingDef, s: FormState, side?: Side) =>
  typeof def.options === "function" ? def.options(def.side ? s.engine[side!] : s.engine.dev) : def.options;

// Fake ref resolution against the server's bare mirror.
export function resolveRef(engine: EngineId, ref: string): { sha: string; bench?: number; error?: string } | null {
  if (!ref.trim()) return null;
  if (ref.includes(" ")) return { sha: "", error: "no such ref in mirror" };
  let h = 0; for (const ch of engine + ref) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  const sha = h.toString(16).padStart(8, "0").slice(0, 7);
  return { sha, bench: ref.includes("nobench") ? undefined : 2_000_000 + (h % 999_983) };
}

export function snapshot(s: FormState) {
  const out: Record<string, unknown> = { type: s.type, title: s.title, preset: s.preset || null };
  for (const side of ["dev", "base"] as Side[]) {
    const ref = s.revision[side] || (side === "base" ? ENGINES[s.engine.base].baseRef : "");
    const r = resolveRef(s.engine[side], ref);
    const bench = s.bench[side] ? { bench: Number(s.bench[side].replace(/[^0-9]/g, "")), benchSource: "typed" } : r?.bench ? { benchSource: "commit" } : { bench: null, benchSource: "missing" };
    out[side] = { engine: ENGINES[s.engine[side]].name, ref, ...r, ...bench };
  }
  for (const def of SETTINGS) {
    if (!appliesTo(def, s.type)) continue;
    if (def.side) for (const side of ["dev", "base"] as Side[]) (out[side] as Vals)[def.key] = resolve(s, def, side).value;
    else out[def.key] = resolve(s, def).value;
  }
  return out;
}

export const presetsFor = (s: FormState) => [...ENGINES[s.engine.dev].presets];
export const GROUPS = ["Time & games", "Statistics", "SPSA", "Scheduling", "Rules", "Per side"] as const;
