import { ApiProblem } from "@/api/fetcher";
import type {
  ClonedPath,
  DraftOverrides,
  DraftSide,
  JsonValue,
  SettingLayer,
  TestDraft,
  TestPreview,
  TestType,
} from "@/api/generated/model";
import {
  type Editor,
  type FileNames,
  type FormSettingPath,
  formatValue,
  type Group,
  NO_FILES,
  type Overrides,
  type OverrideValue,
  rowsOf,
  SETTING_BY_PATH,
  type SettingRow,
  SIDE_SETTINGS,
  type Side,
  sameValue,
  sidedSettings,
} from "./testSettings";

export {
  asParameters,
  type CheckboxFieldSpec,
  type Editor,
  editorOf,
  type FileName,
  type FileNames,
  type FormSettingPath,
  fileNames,
  formatAuditSettingValue,
  formatParameters,
  formatValue,
  type Group,
  groupLabel,
  isNetworkPath,
  labelOf,
  NO_FILES,
  type NumberFieldSpec,
  type Overrides,
  type OverrideValue,
  parseParameters,
  parseSettingValue,
  type ReportRow,
  type ReportSection,
  reportRows,
  rowsOf,
  SETTING_ROWS,
  type SettingRow,
  SIDE_SETTING_ROWS,
  SIDE_SETTINGS,
  type Side,
  type StructuredEditorSpec,
  sameValue,
  sidedSettings,
  TEST_SETTING_AUDIT_LABELS,
} from "./testSettings";

/**
 * The New test form's state and draft translation. Setting definitions live in
 * `testSettings.ts`; this module handles edits across test types, preview stacks,
 * validation error routing, side inputs, and remembered selections.
 *
 * An SPSA test's Tuned configuration plays both sides. The form keeps
 * that configuration as Dev, at Dev's paths (`dev.threads`), and translates at the
 * edges: the draft gives it as `tuned` with its Overrides without a side (`threads`),
 * as do the preview, the server's messages and a clone.
 */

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
  values: Readonly<Partial<Record<ClonedPath, T>>>,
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

/**
 * Where the form keeps an Override: by its path, but an SPRT's maximum games apart from
 * a Fixed-games test's games, which mean different things. Switching type and back
 * keeps each.
 */
type EditKey = FormSettingPath | "sprt:games";

/** The author's Overrides of every type, as the form keeps them while the type changes. */
export type Edits = Readonly<Partial<Record<EditKey, OverrideValue>>>;

function keyOf(path: FormSettingPath, type: TestType): EditKey {
  return path === "games" && type === "sprt" ? "sprt:games" : path;
}

export function withOverride(
  edits: Edits,
  path: FormSettingPath,
  type: TestType,
  value: OverrideValue,
): Edits {
  return { ...edits, [keyOf(path, type)]: value };
}

export function withoutOverride(edits: Edits, path: FormSettingPath, type: TestType): Edits {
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
  const overrides: Partial<Record<FormSettingPath, OverrideValue>> = {};
  for (const row of rowsOf(type)) {
    const value = edits[keyOf(row.path, type)];
    if (value !== undefined) overrides[row.path] = value;
  }
  return overrides;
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
  path: FormSettingPath,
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
  path: FormSettingPath,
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
  path: FormSettingPath,
  overrides: Overrides,
): JsonValue | OverrideValue | undefined {
  if (layers.length > 0 && !layers.some((layer) => layer.applied)) return null;
  return path in overrides ? overrides[path] : defaultLayer(layers)?.value;
}

/** The setting being edited, and whether it was an Override when the edit began. */
export interface Editing {
  path: FormSettingPath;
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

/**
 * Resolves a validation sub-field label for `path`. Currently only `structured` editors
 * declare named sub-field error labels; other editors (such as `parameters`) fall back
 * to the raw sub-field key.
 */
function subfieldLabel(path: FormSettingPath, sub: string): string {
  const editor = SETTING_BY_PATH.get(path)?.editor;
  const labelForKey = (key: string): string =>
    (editor?.kind === "structured" ? editor.errorLabel(key) : undefined) ?? key;
  const indexed = /^(\d+)(?:\.(.+))?$/.exec(sub);
  if (indexed) {
    const line = `Line ${Number(indexed[1]) + 1}`;
    const rest = indexed[2];
    return rest ? `${line} (${labelForKey(rest)})` : line;
  }
  return labelForKey(sub);
}

/**
 * The server's messages for a setting row: those on `path` itself, those on its
 * sub-fields (such as `resign.move_count` or `parameters.0.name`) by sub-field key,
 * and all of them formatted for display under the row when its inline editor is closed.
 */
export function settingErrors(
  fields: Readonly<Record<string, string[]>>,
  path: FormSettingPath,
): { row: string[]; subfields: Record<string, string[]>; all: string[] } {
  const row = fields[path] ?? [];
  const prefix = `${path}.`;
  const subfields: Record<string, string[]> = {};
  const labeled: string[] = [];
  for (const [field, messages] of Object.entries(fields)) {
    if (!field.startsWith(prefix)) continue;
    const sub = field.slice(prefix.length);
    subfields[sub] = messages;
    const label = subfieldLabel(path, sub);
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

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Whether `value` has a preview's shape. Like every response, its values are trusted. */
function isTestPreview(value: unknown): value is TestPreview {
  return (
    isRecord(value) &&
    isRecord(value.settings) &&
    isRecord(value.sources) &&
    isRecord(value.stack) &&
    Array.isArray(value.notices)
  );
}

/**
 * The settings that resolved in a preview refused for its settings, which the server
 * sends beside the problems; none for any other error.
 */
export function refusedPreview(error: unknown): TestPreview | undefined {
  if (!(error instanceof ApiProblem) || !("preview" in error.body)) return undefined;
  return isTestPreview(error.body.preview) ? error.body.preview : undefined;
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
