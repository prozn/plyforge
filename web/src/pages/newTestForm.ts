import { ApiProblem } from "@/api/fetcher";
import {
  type DraftOverrides,
  type DraftSide,
  type DrawAdjudication,
  EloModel,
  type JsonValue,
  ParameterKind,
  type ResignAdjudication,
  ScaleMethod,
  type SettingLayer,
  type SidedSettings,
  type SideSettings,
  type SpsaParameter,
  type TestDraft,
  type TestPreview,
  type TestType,
} from "@/api/generated/model";
import { SCALE_METHOD_LABELS } from "./engineSettings";
import { type FileState, shortHash } from "./fileLabels";

/**
 * The New test form's settings: each one the defaults stack resolves, by its path in
 * the preview (`tc`, `dev.threads`), with how the form edits it. The server owns the
 * rules and limits; the form knows only which settings each test type has, so that the
 * edits of another type's settings wait, unsent, until the type comes back.
 *
 * An SPSA test's Tuned configuration plays both sides. The form keeps
 * that configuration as Dev, at Dev's paths (`dev.threads`), and translates at the
 * edges: the draft gives it as `tuned` with its Overrides without a side (`threads`),
 * as do the preview, the server's messages and a clone.
 */

export type Side = "dev" | "base";

export type Group = "Time & games" | "Statistics" | "SPSA" | "Scheduling" | "Rules" | "Per side";

type Choice = { value: string; label: string };

/**
 * How a setting is edited: free text, a number, one of a few values, on or off, a
 * side's Build profile, a live Book or none, a live Network of the side's Engine or
 * none, a number that may also be explicitly none
 * (`null`), as an SPRT's maximum games is "no maximum", or an SPSA test's parameters.
 */
export type Editor =
  | { kind: "text"; allowBlank?: boolean }
  | { kind: "number" }
  | { kind: "choice"; choices: Choice[] }
  | { kind: "switch" }
  | { kind: "profile" }
  | { kind: "book" }
  | { kind: "network" }
  | { kind: "nullable"; none: string }
  | { kind: "parameters" }
  | { kind: "resign" }
  | { kind: "draw" };

interface SettingDef {
  path: string;
  label: string;
  group: Group;
  types: readonly TestType[];
  editor: Editor;
  // False for a setting the instance's defaults never give.
  inInstance?: boolean;
  // More on the setting, shown on hovering its label.
  help?: string;
}

const ALL: readonly TestType[] = ["fixed_games", "sprt", "spsa"];
// The types that play a number of games, rather than of Iterations.
const GAMES: readonly TestType[] = ["fixed_games", "sprt"];
const SPRT: readonly TestType[] = ["sprt"];
const SPSA: readonly TestType[] = ["spsa"];

const ELO_MODEL_LABELS: Record<EloModel, string> = {
  normalized: "Normalised Elo",
  logistic: "Logistic Elo",
};

// Each side's settings. `inEngine` is false for one an Engine's defaults never give: its
// default Network is chosen among its Networks.
export const SIDE_SETTINGS = [
  {
    key: "profile",
    sharedLabel: "Build profile",
    label: "Build profile",
    editor: "profile",
    inInstance: false,
    inEngine: true,
  },
  {
    key: "network",
    sharedLabel: "Network",
    label: "Network",
    editor: "network",
    inInstance: false,
    inEngine: false,
  },
  {
    key: "threads",
    sharedLabel: "Threads",
    label: "threads",
    editor: "number",
    inInstance: true,
    inEngine: true,
  },
  {
    key: "hash",
    sharedLabel: "Hash",
    label: "Hash",
    editor: "number",
    inInstance: true,
    inEngine: true,
  },
  {
    key: "options",
    sharedLabel: "Extra UCI options",
    label: "extra UCI options",
    editor: "text",
    inInstance: false,
    inEngine: true,
  },
] as const;

export const SIDE_SETTING_ROWS = (["dev", "base"] as const).flatMap((side) =>
  SIDE_SETTINGS.map((setting) => ({
    ...setting,
    side,
    editor: { kind: setting.editor, allowBlank: setting.key === "options" },
    help:
      setting.key === "options"
        ? "Space-separated name=value options; quote names or values containing spaces. Replaces the whole field. Blank means no extra options; reset to inherit. Threads, Hash and Syzygy are set separately."
        : undefined,
    sharedPath: `dev.${setting.key}` as const,
    path: `${side}.${setting.key}` as const,
    snapshotKey: `${side}_${setting.key}` as const,
    label: `${side === "dev" ? "Dev" : "Base"} ${setting.label}`,
    group: "Per side" as const,
    // An SPSA test's one configuration is Dev's.
    types: side === "dev" ? ALL : GAMES,
  })),
);

// Every setting the form shows, in the order it lists them.
const ROWS = [
  {
    path: "tc",
    label: "Time control",
    group: "Time & games",
    types: ALL,
    editor: { kind: "text" },
    help: [
      "What both sides play every move at, at Reference NPS:",
      "a clock, [moves/]seconds[+increment], such as 10+0.1 or 40/60;",
      "MT=<ms>, a fixed time a move, such as MT=100;",
      "N=<nodes>, a fixed number of nodes a move, such as N=25000;",
      "D=<depth>, a fixed depth a move, up to 255, such as D=12.",
      "Clocks and movetimes scale to each worker's speed; nodes and depth never do.",
    ].join("\n"),
  },
  {
    path: "games",
    label: "Games",
    group: "Time & games",
    types: GAMES,
    editor: { kind: "nullable", none: "no maximum" },
  },
  { path: "elo0", label: "Elo0", group: "Statistics", types: SPRT, editor: { kind: "number" } },
  { path: "elo1", label: "Elo1", group: "Statistics", types: SPRT, editor: { kind: "number" } },
  {
    path: "elo_model",
    label: "Bounds in",
    group: "Statistics",
    types: SPRT,
    editor: {
      kind: "choice",
      choices: Object.values(EloModel).map((m) => ({ value: m, label: ELO_MODEL_LABELS[m] })),
    },
  },
  { path: "alpha", label: "α", group: "Statistics", types: SPRT, editor: { kind: "number" } },
  { path: "beta", label: "β", group: "Statistics", types: SPRT, editor: { kind: "number" } },
  {
    path: "iterations",
    label: "Iterations",
    group: "Time & games",
    types: SPSA,
    editor: { kind: "number" },
  },
  {
    path: "parameters",
    label: "Parameters",
    group: "SPSA",
    types: SPSA,
    editor: { kind: "parameters" },
    // An Engine's own: the instance has no parameters to tune.
    inInstance: false,
  },
  { path: "spsa_alpha", label: "α", group: "SPSA", types: SPSA, editor: { kind: "number" } },
  { path: "spsa_gamma", label: "γ", group: "SPSA", types: SPSA, editor: { kind: "number" } },
  { path: "a_ratio", label: "A-ratio", group: "SPSA", types: SPSA, editor: { kind: "number" } },
  {
    path: "pairs_per_perturbation",
    label: "Pairs per Perturbation",
    group: "SPSA",
    types: SPSA,
    editor: { kind: "nullable", none: "automatic" },
  },
  {
    path: "priority",
    label: "Priority",
    group: "Scheduling",
    types: ALL,
    editor: { kind: "number" },
  },
  {
    path: "throughput",
    label: "Throughput",
    group: "Scheduling",
    types: ALL,
    editor: { kind: "number" },
  },
  {
    path: "scale_method",
    label: "Scale by",
    group: "Scheduling",
    types: ALL,
    editor: {
      kind: "choice",
      choices: Object.values(ScaleMethod).map((m) => ({ value: m, label: SCALE_METHOD_LABELS[m] })),
    },
  },
  {
    path: "syzygy",
    label: "Syzygy tables",
    group: "Rules",
    types: ALL,
    editor: { kind: "nullable", none: "none" },
  },
  {
    path: "resign",
    label: "Resign adjudication",
    group: "Rules",
    types: ALL,
    editor: { kind: "resign" },
    help: "fastchess -resign: adjudicate a loss when evaluation stays at or below -score cp for move_count consecutive moves (both sides if two-sided).",
  },
  {
    path: "draw",
    label: "Draw adjudication",
    group: "Rules",
    types: ALL,
    editor: { kind: "draw" },
    help: "fastchess -draw: adjudicate a draw from move_number onward when both sides' evaluations stay within score cp of 0 for move_count consecutive moves.",
  },
  { path: "book", label: "Book", group: "Rules", types: ALL, editor: { kind: "book" } },
  {
    path: "save_pgns",
    label: "Save PGNs",
    group: "Rules",
    types: ALL,
    editor: { kind: "switch" },
  },
  ...SIDE_SETTING_ROWS,
] as const satisfies readonly SettingDef[];

/**
 * What a clone's changed Reference NPS means for its time control: it scales a clock or
 * movetime, but never nodes or depth.
 */
export function referenceNpsNote(tc: string, now: number, was: number, test: number): string {
  const change = `Reference NPS is now ${now.toLocaleString()}`;
  const before = `#${test} had ${was.toLocaleString()}`;
  if (/^[ND]=/.test(tc)) {
    return `${change}; ${before}. It doesn't scale a nodes or depth time control.`;
  }
  return `${change}, which scales the time control; ${before}.`;
}

/** A setting by its path in the preview: `tc`, or `dev.threads` for a side's. */
export type SettingPath = (typeof ROWS)[number]["path"];

export interface SettingRow extends SettingDef {
  path: SettingPath;
}

export const SETTING_ROWS: readonly SettingRow[] = ROWS;

/** The settings a test of `type` has. */
export function rowsOf(type: TestType): SettingRow[] {
  return SETTING_ROWS.filter((row) => row.types.includes(type));
}

/**
 * A setting's label as the form shows it, such as "Maximum games" for an SPRT, or
 * "Threads" for an SPSA test's one configuration.
 */
export function labelOf(row: SettingRow, type: TestType): string {
  if (type === "spsa") {
    const side = SIDE_SETTING_ROWS.find((candidate) => candidate.path === row.path);
    if (side) return side.sharedLabel;
  }
  return row.path === "games" && type === "sprt" ? "Maximum games" : row.label;
}

/** A group's heading as the form shows it: an SPSA test has one configuration. */
export function groupLabel(group: Group, type: TestType): string {
  return group === "Per side" && type === "spsa" ? "Tuned configuration" : group;
}

const SIDE_KEYS: ReadonlySet<string> = new Set(SIDE_SETTINGS.map((setting) => setting.key));

/**
 * Where the form keeps a setting the server names by `path`: an SPSA test's one
 * configuration's (`threads`) at Dev's (`dev.threads`).
 */
export function formPath(path: string, type: TestType): string {
  return type === "spsa" && SIDE_KEYS.has(path) ? `dev.${path}` : path;
}

/** Values by the server's paths, at the form's. */
export function atFormPaths<T>(
  values: Readonly<Record<string, T>>,
  type: TestType,
): Record<string, T> {
  return Object.fromEntries(
    Object.entries(values).map(([path, value]) => [formPath(path, type), value]),
  );
}

/** A preview of a draft of `type` by the form's paths. */
export function formPreview<P extends Pick<TestPreview, "sources" | "stack">>(
  preview: P,
  type: TestType,
): P {
  return {
    ...preview,
    sources: atFormPaths(preview.sources, type),
    stack: atFormPaths(preview.stack, type),
  };
}

/** How the form edits a setting of a test of `type`: only an SPRT may have no maximum. */
export function editorOf(row: SettingRow, type: TestType): Editor {
  return row.path === "games" && type !== "sprt" ? { kind: "number" } : row.editor;
}

export type OverrideValue =
  | string
  | number
  | boolean
  | null
  | SpsaParameter[]
  | ResignAdjudication
  | DrawAdjudication;

/**
 * The Overrides of a draft of one type, by path. A path that is present is an Override,
 * whatever its value, even one equal to the default; `null` is an explicit none, such as
 * "no maximum".
 */
export type Overrides = Readonly<Partial<Record<SettingPath, OverrideValue>>>;

/**
 * Where the form keeps an Override: by its path, but an SPRT's maximum games apart from
 * a Fixed-games test's games, which mean different things. Switching type and back
 * keeps each.
 */
type EditKey = SettingPath | "sprt:games";

/** The author's Overrides of every type, as the form keeps them while the type changes. */
export type Edits = Readonly<Partial<Record<EditKey, OverrideValue>>>;

function keyOf(path: SettingPath, type: TestType): EditKey {
  return path === "games" && type === "sprt" ? "sprt:games" : path;
}

export function withOverride(
  edits: Edits,
  path: SettingPath,
  type: TestType,
  value: OverrideValue,
): Edits {
  return { ...edits, [keyOf(path, type)]: value };
}

export function withoutOverride(edits: Edits, path: SettingPath, type: TestType): Edits {
  const { [keyOf(path, type)]: _, ...rest } = edits;
  return rest;
}

/**
 * What changing one side's Engine does to the Overrides: the side's Build profile and
 * Network and extra options belong to its old Engine, so their Overrides go. The others stay.
 */
export function withEngineChanged(edits: Edits, side: Side): Edits {
  const {
    [`${side}.profile` as const]: _,
    [`${side}.network` as const]: __,
    [`${side}.options` as const]: ___,
    ...rest
  } = edits;
  return rest;
}

/** The Overrides a test of `type` has, by path: the edits of its settings. */
export function overridesOf(edits: Edits, type: TestType): Overrides {
  const overrides: Partial<Record<SettingPath, OverrideValue>> = {};
  for (const row of rowsOf(type)) {
    const value = edits[keyOf(row.path, type)];
    if (value !== undefined) overrides[row.path] = value;
  }
  return overrides;
}

function numberAt(overrides: Overrides, path: SettingPath): number | undefined {
  const value = overrides[path];
  return typeof value === "number" ? value : undefined;
}

function nullableAt(overrides: Overrides, path: SettingPath): number | null | undefined {
  const value = overrides[path];
  return value === null || typeof value === "number" ? value : undefined;
}

function parametersAt(overrides: Overrides, path: SettingPath): SpsaParameter[] | undefined {
  const value = overrides[path];
  return Array.isArray(value) ? value : undefined;
}

function stringAt(overrides: Overrides, path: SettingPath): string | undefined {
  const value = overrides[path];
  return typeof value === "string" ? value : undefined;
}

function sideOf(overrides: Overrides, side: Side): SideSettings | undefined {
  const values: SideSettings = {};
  for (const setting of SIDE_SETTINGS) {
    const path = `${side}.${setting.key}` as const;
    if (setting.editor === "profile" || setting.editor === "text") {
      const value = stringAt(overrides, path);
      if (value !== undefined) values[setting.key] = value;
    } else if (setting.editor === "network") {
      const value = overrides[path];
      if (typeof value === "string" || value === null) values[setting.key] = value;
    } else {
      const value = numberAt(overrides, path);
      if (value !== undefined) values[setting.key] = value;
    }
  }
  return Object.keys(values).length > 0 ? values : undefined;
}

/**
 * The Overrides a draft of `type` sends: only those of settings the type has. A setting
 * left out inherits. An SPSA test's one configuration's go without a side.
 */
export function draftOverrides(edits: Edits, type: TestType): DraftOverrides {
  const { dev, base, ...testWide } = sidedSettings(overridesOf(edits, type));
  if (type === "spsa") return { ...testWide, ...dev };
  return { ...testWide, ...(dev && { dev }), ...(base && { base }) };
}

/**
 * What saving Overrides as a Preset of Dev's Engine, which has the Networks with the
 * hashes `devNetworks`, does otherwise than the author may expect. A Preset holds one
 * value of each per-side setting, so Dev's wins where the sides differ; Base's alone
 * stands for both, but for a Network Dev's Engine doesn't have.
 */
export function presetNotes(overrides: Overrides, devNetworks: ReadonlySet<string>): string[] {
  const notes: string[] = [];
  const differ = SIDE_SETTINGS.some(
    ({ key }) =>
      `dev.${key}` in overrides &&
      `base.${key}` in overrides &&
      !sameValue(overrides[`dev.${key}`], overrides[`base.${key}`]),
  );
  if (differ) {
    notes.push(
      "A Preset holds one value of each per-side setting, for both sides. Dev and Base differ here, so Dev's is saved.",
    );
  }
  const baseNetwork = overrides["base.network"];
  if (
    !("dev.network" in overrides) &&
    typeof baseNetwork === "string" &&
    !devNetworks.has(baseNetwork)
  ) {
    notes.push("Base's Network isn't one of Dev's Engine's, so the Preset leaves it out.");
  }
  return notes;
}

/** Values by path as a layer's settings: test-wide ones, and each side's. */
export function sidedSettings(given: Overrides): SidedSettings {
  const sent: SidedSettings = {};
  const tc = stringAt(given, "tc");
  const games = nullableAt(given, "games");
  const eloModel = Object.values(EloModel).find((m) => m === given.elo_model);
  const scaleMethod = Object.values(ScaleMethod).find((m) => m === given.scale_method);
  const syzygy = nullableAt(given, "syzygy");
  const book = given.book;
  const dev = sideOf(given, "dev");
  const base = sideOf(given, "base");
  if (tc !== undefined) sent.tc = tc;
  if (games !== undefined) sent.games = games;
  const numbers = [
    "elo0",
    "elo1",
    "alpha",
    "beta",
    "iterations",
    "spsa_alpha",
    "spsa_gamma",
    "a_ratio",
    "priority",
    "throughput",
  ] as const;
  for (const key of numbers) {
    const value = numberAt(given, key);
    if (value !== undefined) sent[key] = value;
  }
  const pairs = nullableAt(given, "pairs_per_perturbation");
  if (pairs !== undefined) sent.pairs_per_perturbation = pairs;
  const parameters = parametersAt(given, "parameters");
  if (parameters !== undefined) sent.parameters = parameters;
  if (eloModel !== undefined) sent.elo_model = eloModel;
  if (scaleMethod !== undefined) sent.scale_method = scaleMethod;
  if (syzygy !== undefined) sent.syzygy = syzygy;
  const resign = given.resign === null ? null : asResign(given.resign);
  if (resign !== undefined) sent.resign = resign;
  const draw = given.draw === null ? null : asDraw(given.draw);
  if (draw !== undefined) sent.draw = draw;
  if (typeof book === "string" || book === null) sent.book = book;
  if (typeof given.save_pgns === "boolean") sent.save_pgns = given.save_pgns;
  if (dev !== undefined) sent.dev = dev;
  if (base !== undefined) sent.base = base;
  return sent;
}

/** What the form shows of a Book or Network a setting names. */
export interface FileName {
  sha256: string;
  name: string;
  state: FileState;
}

/** Books, or one Engine's Networks, by hash, for showing the ones settings name. */
export type FileNames = ReadonlyMap<string, FileName>;

export const NO_FILES: FileNames = new Map();

export function fileNames(files: readonly FileName[]): FileNames {
  return new Map(files.map((file) => [file.sha256, file]));
}

const FILE_STATE_MARKS: Record<FileState, string> = {
  live: "",
  deleted: " (Deleted)",
  missing: " (File missing)",
};

/**
 * A Book or Network by name, marked when tests may not choose it: deleted, or its file
 * missing. By its short hash if it isn't listed.
 */
function fileNameOf(sha256: string, files: FileNames): string {
  const file = files.get(sha256);
  if (file === undefined) return shortHash(sha256);
  return file.name + FILE_STATE_MARKS[file.state];
}

/** Whether a setting is a side's Network. */
export function isNetworkPath(path: SettingPath): path is "dev.network" | "base.network" {
  return path === "dev.network" || path === "base.network";
}

/**
 * A setting's value as the settings list shows it, naming a Book from `books` and a
 * side's Network from `networks`, its Engine's.
 */
export function formatValue(
  path: SettingPath,
  value: JsonValue | null | undefined,
  books: FileNames = NO_FILES,
  networks: FileNames = NO_FILES,
): string {
  if (value === undefined) return "–";
  if (path === "book") return typeof value === "string" ? fileNameOf(value, books) : "No Book";
  if (isNetworkPath(path)) {
    return typeof value === "string" ? fileNameOf(value, networks) : "No Network";
  }
  const parameters = path === "parameters" ? asParameters(value) : undefined;
  if (parameters) return parameters.map((p) => p.name).join(", ");
  if (isAdjudicationPath(path)) {
    const formatted = formatAdjudication(path, value);
    if (formatted !== undefined) return formatted;
  }
  const row = SETTING_ROWS.find((r) => r.path === path);
  if (value === null) {
    if (row?.editor.kind === "nullable") return row.editor.none;
    return row?.group === "Per side" && row.editor.kind === "number" ? "engine default" : "–";
  }
  if (path === "syzygy" && typeof value === "number") return `${value}-piece`;
  if (row?.editor.kind === "text" && row.editor.allowBlank && value === "") return "None";
  if (typeof value === "boolean") return value ? "On" : "Off";
  if (row?.editor.kind === "choice") {
    const choice = row.editor.choices.find((c) => c.value === value);
    if (choice) return choice.label;
  }
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Whether two settings' values are the same, comparing lists item by item and objects
 * key by key, whatever order the keys come in: the database may reorder an object's.
 */
export function sameValue(a: unknown, b: unknown): boolean {
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((item, index) => sameValue(item, b[index]));
  }
  if (isRecord(a) && isRecord(b)) {
    const keys = Object.keys(a);
    return (
      keys.length === Object.keys(b).length &&
      keys.every((key) => Object.hasOwn(b, key) && sameValue(a[key], b[key]))
    );
  }
  return a === b;
}

/** A parameter's kind, if `value` names one. */
function parameterKindOf(value: unknown): ParameterKind | undefined {
  return Object.values(ParameterKind).find((kind) => kind === value);
}

function asParameter(value: unknown): SpsaParameter | undefined {
  if (!isRecord(value)) return undefined;
  const { name, kind, start, min, max, c_end, r_end } = value;
  const parameterKind = parameterKindOf(kind);
  if (typeof name !== "string" || parameterKind === undefined) return undefined;
  if (
    typeof start !== "number" ||
    typeof min !== "number" ||
    typeof max !== "number" ||
    typeof c_end !== "number" ||
    typeof r_end !== "number"
  ) {
    return undefined;
  }
  return { name, kind: parameterKind, start, min, max, c_end, r_end };
}

/** A layer's value as SPSA parameters, if it is a list of them. */
export function asParameters(value: unknown): SpsaParameter[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const parameters = value.map(asParameter);
  return parameters.every((p) => p !== undefined) ? parameters : undefined;
}

/** A layer's value as resignation adjudication, if it has its fields. */
export function asResign(value: unknown): ResignAdjudication | undefined {
  if (!isRecord(value)) return undefined;
  const { move_count, score, two_sided } = value;
  if (typeof move_count !== "number" || typeof score !== "number") return undefined;
  if (two_sided !== undefined && typeof two_sided !== "boolean") return undefined;
  return { move_count, score, two_sided: two_sided ?? false };
}

/** A layer's value as draw adjudication, if it has its fields. */
export function asDraw(value: unknown): DrawAdjudication | undefined {
  if (!isRecord(value)) return undefined;
  const { move_number, move_count, score } = value;
  if (
    typeof move_number !== "number" ||
    typeof move_count !== "number" ||
    typeof score !== "number"
  ) {
    return undefined;
  }
  return { move_number, move_count, score };
}

function movesLabel(count: number): string {
  return count === 1 ? "1 move" : `${count} moves`;
}

export function formatResign(rule: ResignAdjudication): string {
  return `${movesLabel(rule.move_count)}, ${rule.score} cp${rule.two_sided ? ", two-sided" : ""}`;
}

export function formatDraw(rule: DrawAdjudication): string {
  return `move ${rule.move_number}, ${movesLabel(rule.move_count)}, ${rule.score} cp`;
}

export type AdjudicationPath = "resign" | "draw";

export const ADJUDICATION_RULES = {
  resign: { parse: asResign, format: formatResign },
  draw: { parse: asDraw, format: formatDraw },
} as const;

export function isAdjudicationPath(path: string): path is AdjudicationPath {
  return path === "resign" || path === "draw";
}

export function formatAdjudication(path: AdjudicationPath, value: unknown): string | undefined {
  if (value === null) return "Off";
  if (path === "resign") {
    const rule = ADJUDICATION_RULES.resign.parse(value);
    return rule && ADJUDICATION_RULES.resign.format(rule);
  }
  const rule = ADJUDICATION_RULES.draw.parse(value);
  return rule && ADJUDICATION_RULES.draw.format(rule);
}

const PARAMETER_FIELDS = "name, int or float, start, min, max, c_end and r_end";
const NUMBER_FIELDS = ["start", "min", "max", "c_end", "r_end"] as const;

/**
 * An SPSA test's parameters as the form edits them: one per line, as OpenBench takes
 * them, `name, int or float, start, min, max, c_end, r_end`. The server checks the
 * values; the form checks only that each line has them.
 */
export function parseParameters(text: string): { parameters: SpsaParameter[] } | { error: string } {
  const parameters: SpsaParameter[] = [];
  const lines = text.split("\n");
  for (const [index, line] of lines.entries()) {
    if (line.trim() === "") continue;
    const at = `Line ${index + 1}`;
    const [name, kind, ...rest] = line.split(",").map((field) => field.trim());
    if (name === undefined || kind === undefined || rest.length !== NUMBER_FIELDS.length) {
      return { error: `${at}: give ${PARAMETER_FIELDS}.` };
    }
    const parameterKind = parameterKindOf(kind);
    if (parameterKind === undefined)
      return { error: `${at}: the kind is int or float, not ${kind}.` };
    const numbers: number[] = [];
    for (const [i, field] of NUMBER_FIELDS.entries()) {
      const value = rest[i] === "" ? Number.NaN : Number(rest[i]);
      if (!Number.isFinite(value)) return { error: `${at}: ${field} is not a number.` };
      numbers.push(value);
    }
    const [start = 0, min = 0, max = 0, c_end = 0, r_end = 0] = numbers;
    parameters.push({ name, kind: parameterKind, start, min, max, c_end, r_end });
  }
  return { parameters };
}

/** Parameters as the form edits them, one per line. */
export function formatParameters(parameters: readonly SpsaParameter[]): string {
  return parameters
    .map((p) => [p.name, p.kind, p.start, p.min, p.max, p.c_end, p.r_end].join(", "))
    .join("\n");
}

/** The layer that gives a setting its value: the last one that applies. */
function winner(layers: readonly SettingLayer[]): SettingLayer | undefined {
  return layers.findLast((layer) => layer.applied);
}

/** What a setting would be without its Override: the defaults' value. */
export function defaultLayer(layers: readonly SettingLayer[]): SettingLayer | undefined {
  return winner(layers.filter((layer) => layer.source !== "override"));
}

/**
 * The tag beside a setting: "Override", or the layer it comes from by name: the
 * instance, the Engine's name or the Preset's name.
 */
export function sourceTag(
  layers: readonly SettingLayer[] | undefined,
  overridden: boolean,
): { source: SettingLayer["source"]; text: string } {
  if (overridden) return { source: "override", text: "Override" };
  const top = layers && defaultLayer(layers);
  if (top === undefined) return { source: "instance", text: "–" };
  return { source: top.source, text: top.label };
}

/** The whole stack, lowest first, for the tag's hover: one line per layer. */
export function stackTitle(
  path: SettingPath,
  layers: readonly SettingLayer[],
  books: FileNames = NO_FILES,
  networks: FileNames = NO_FILES,
): string {
  return layers
    .map((layer) => {
      const value = formatValue(path, layer.value, books, networks);
      return `${layer.label}: ${value}${layer.applied ? "" : " (doesn't apply)"}`;
    })
    .join("\n");
}

/**
 * The layers that gave a setting a value, with the form's own Override on top. The
 * Override applies unless the preview says it doesn't, as for the Network of a side
 * whose Build profile sets no network make variable.
 */
export function stackWith(
  preview: TestPreview | undefined,
  path: SettingPath,
  overrides: Overrides,
): SettingLayer[] {
  const stack = preview?.stack[path] ?? [];
  const layers = stack.filter((layer) => layer.source !== "override");
  if (!(path in overrides)) return layers;
  const applied = stack.find((layer) => layer.source === "override")?.applied ?? true;
  return [
    ...layers,
    { source: "override", label: "Override", value: overrides[path] ?? null, applied },
  ];
}

/**
 * A setting's value as the test would take it: the form's Override, or else the
 * defaults'. None where the stack has layers but applies none of them, as for the
 * Network of a side whose Build profile sets no network make variable.
 */
export function effectiveValue(
  layers: readonly SettingLayer[],
  path: SettingPath,
  overrides: Overrides,
): JsonValue | OverrideValue | undefined {
  if (layers.length > 0 && !layers.some((layer) => layer.applied)) return null;
  return path in overrides ? overrides[path] : defaultLayer(layers)?.value;
}

/** The setting being edited, and whether it was an Override when the edit began. */
export interface Editing {
  path: SettingPath;
  wasChanged: boolean;
}

/**
 * The settings of `type` split as the form lists them: those changed from the
 * defaults, then the rest. A setting being edited stays where it was until the edit
 * finishes, so `editing` names it and whether it was changed when the edit began.
 */
export function splitRows(
  type: TestType,
  edits: Edits,
  editing: Editing | null,
): { changed: SettingRow[]; defaults: SettingRow[] } {
  const applicable = overridesOf(edits, type);
  const isChanged = (row: SettingRow) =>
    editing?.path === row.path ? editing.wasChanged : row.path in applicable;
  const rows = rowsOf(type);
  return { changed: rows.filter(isChanged), defaults: rows.filter((row) => !isChanged(row)) };
}

/** The groups of `rows`, in order, each with its rows. */
export function grouped(rows: readonly SettingRow[]): [Group, SettingRow[]][] {
  const groups = new Map<Group, SettingRow[]>();
  for (const row of rows) groups.set(row.group, [...(groups.get(row.group) ?? []), row]);
  return [...groups];
}

/**
 * An edit as typed, as the value of its Override: a number for a number, or undefined
 * when the text is blank or not a number, which leaves the setting as it was. Extra
 * options accept blank as an explicit value. An
 * explicit none is its own button, never a blank field.
 */
export function parseEdit(editor: Editor, text: string): string | number | undefined {
  const trimmed = text.trim();
  if (trimmed === "") return editor.kind === "text" && editor.allowBlank ? "" : undefined;
  if (editor.kind === "number" || editor.kind === "nullable") {
    const value = Number(trimmed);
    return Number.isFinite(value) ? value : undefined;
  }
  return trimmed;
}

function sentence(text: string): string {
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

/**
 * Where a validation issue belongs on the form: a setting's path (`tc`, `dev.threads`),
 * `dev.ref`, `base.bench`, `preset`, `title` and so on; undefined for one the form
 * shows apart.
 */
export function fieldOf(
  loc: readonly (string | number)[],
  type: TestType = "fixed_games",
): string | undefined {
  const [first, second, ...rest] = loc;
  if (first === "settings") return formPath([second, ...rest].join("."), type);
  if (first !== "body") return undefined;
  if (second === "overrides") return formPath(rest.join("."), type);
  if (second === "dev" || second === "base") return [second, ...rest].join(".");
  // An SPSA test's one configuration is Dev on the form.
  if (second === "tuned") return ["dev", ...rest].join(".");
  return typeof second === "string" ? second : undefined;
}

const SUBFIELD_LABELS: Readonly<Record<string, string>> = {
  move_number: "Move number",
  move_count: "Move count",
  score: "Score",
  two_sided: "Two-sided",
};

function subfieldLabel(sub: string): string {
  const indexed = /^(\d+)(?:\.(.+))?$/.exec(sub);
  if (indexed) {
    const line = `Line ${Number(indexed[1]) + 1}`;
    const rest = indexed[2];
    return rest ? `${line} (${SUBFIELD_LABELS[rest] ?? rest})` : line;
  }
  return SUBFIELD_LABELS[sub] ?? sub;
}

/**
 * The server's messages for a setting row: those on `path` itself, those on its
 * sub-fields (such as `resign.move_count` or `parameters.0.name`) by sub-field key,
 * and all of them formatted for display under the row when its inline editor is closed.
 */
export function settingErrors(
  fields: Readonly<Record<string, string[]>>,
  path: SettingPath,
): { row: string[]; subfields: Record<string, string[]>; all: string[] } {
  const row = fields[path] ?? [];
  const prefix = `${path}.`;
  const subfields: Record<string, string[]> = {};
  const labeled: string[] = [];
  for (const [field, messages] of Object.entries(fields)) {
    if (!field.startsWith(prefix)) continue;
    const sub = field.slice(prefix.length);
    subfields[sub] = messages;
    const label = subfieldLabel(sub);
    for (const message of messages) labeled.push(`${label}: ${message}`);
  }
  return { row, subfields, all: [...row, ...labeled] };
}

/** Whether `field` belongs to one of `shown` setting paths (directly or as a sub-field). */
export function matchesShownPath(field: string, shown: ReadonlySet<string>): boolean {
  if (shown.has(field)) return true;
  for (const path of shown) {
    if (field.startsWith(`${path}.`)) return true;
  }
  return false;
}

/**
 * The server's messages beside the fields they name, and those that name none, such as
 * a Revision that can't be found, apart.
 */
export function fieldErrors(
  error: Error | null,
  type: TestType = "fixed_games",
): {
  fields: Record<string, string[]>;
  rest: string[];
} {
  const fields: Record<string, string[]> = {};
  const rest: string[] = [];
  if (error === null) return { fields, rest };
  if (!(error instanceof ApiProblem) || error.errors.length === 0) {
    return { fields, rest: [error.message] };
  }
  for (const issue of error.errors) {
    const field = fieldOf(issue.loc, type);
    const message = sentence(issue.msg);
    if (field === undefined || field === "") rest.push(message);
    else fields[field] = [...(fields[field] ?? []), message];
  }
  return { fields, rest };
}

/**
 * What the author gives of a side, none of which is a default: its Engine by slug
 * (null for the one the form starts on: the link's or the remembered one for Dev, Dev's
 * for Base), and its Revision and Bench as typed.
 */
export interface SideInputs {
  engine: string | null;
  ref: string;
  bench: string;
}

export type Sides = Readonly<Record<Side, SideInputs>>;

const BLANK_SIDE: SideInputs = { engine: null, ref: "", bench: "" };
export const BLANK_SIDES: Sides = { dev: BLANK_SIDE, base: BLANK_SIDE };

export function withSide(sides: Sides, side: Side, change: Partial<SideInputs>): Sides {
  const next = { ...sides[side], ...change };
  return side === "dev" ? { ...sides, dev: next } : { ...sides, base: next };
}

/**
 * Picking a side's Engine. Its Build profile Override belongs to the old Engine, so it
 * goes, as do Base's typed Revision and Bench; Base follows Dev's Engine until picked, so
 * picking Dev's does the same to Base then.
 */
export function withEngine(
  sides: Sides,
  edits: Edits,
  side: Side,
  slug: string,
): { sides: Sides; edits: Edits } {
  // Base's Revision and Bench name a commit of its old Engine.
  const blank = { ref: "", bench: "" };
  let next = withSide(sides, side, side === "base" ? { engine: slug, ...blank } : { engine: slug });
  let kept = withEngineChanged(edits, side);
  if (side === "dev" && sides.base.engine === null) {
    next = withSide(next, "base", blank);
    kept = withEngineChanged(kept, "base");
  }
  return { sides: next, edits: kept };
}

/** A side as a draft gives it: a blank Revision or Bench is left to the server. */
export function draftSide(inputs: SideInputs, engine: string): DraftSide {
  const ref = inputs.ref.trim();
  const bench = inputs.bench.trim();
  return { engine, ref: ref || null, bench: bench === "" ? null : Number(bench) };
}

/** What the form drafts from: its inputs, and each side's Engine as it resolved them. */
export interface DraftInputs {
  type: TestType;
  sides: Sides;
  dev: string;
  base: string;
  preset: string | null;
  edits: Edits;
  cloneOf?: number;
}

/**
 * The draft the form sends: Dev and Base, or for an SPSA test its one configuration,
 * Dev on the form, as `tuned`.
 */
export function testDraft(inputs: DraftInputs): TestDraft {
  const { type, sides, preset, edits, cloneOf } = inputs;
  const dev = draftSide(sides.dev, inputs.dev);
  const shape =
    type === "spsa" ? { tuned: dev } : { dev, base: draftSide(sides.base, inputs.base) };
  return {
    type,
    ...shape,
    preset,
    overrides: draftOverrides(edits, type),
    ...(cloneOf !== undefined && { clone_of: cloneOf }),
  };
}

/** A draft's Engines by slug: an SPSA test's one Engine plays both sides. */
export function draftEngines(draft: TestDraft): { dev: string; base: string } | undefined {
  const dev = draft.tuned ?? draft.dev;
  const base = draft.tuned ?? draft.base;
  return dev && base ? { dev: dev.engine, base: base.engine } : undefined;
}

/**
 * The viewer's last Dev Engine and Preset, which the form starts on next time. Kept
 * per account, as people may share a browser.
 */
export interface Remembered {
  engine: string;
  preset: string | null;
}

function rememberedKey(username: string): string {
  return `plyforge.newTest.last.${username}`;
}

export function recall(username: string): Remembered | null {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(rememberedKey(username)) ?? "null");
    if (typeof stored !== "object" || stored === null) return null;
    const engine = "engine" in stored ? stored.engine : undefined;
    const preset = "preset" in stored ? stored.preset : undefined;
    if (typeof engine !== "string") return null;
    return { engine, preset: typeof preset === "string" ? preset : null };
  } catch {
    return null;
  }
}

export function remember(username: string, value: Remembered): void {
  try {
    localStorage.setItem(rememberedKey(username), JSON.stringify(value));
  } catch {
    // Storage may be off; the form starts on the first Engine instead.
  }
}
