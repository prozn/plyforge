import type {
  InstanceDefaults,
  JsonValue,
  PresetSettings,
  SidedSettings,
  Source,
  TestClone,
  TestType,
} from "@/api/generated/model";
import {
  type Editor,
  type Edits,
  editorOf,
  labelOf,
  type Overrides,
  type OverrideValue,
  rowsOf,
  SETTING_ROWS,
  type SettingPath,
  type SettingRow,
  type Sides,
  sidedSettings,
  withOverride,
} from "./newTestForm";

/**
 * The layers of the defaults stack people edit, and clones of tests, by the settings'
 * paths in the New test form (`tc`, `dev.threads`). The instance's `threads` and a
 * Preset's `profile` and `threads` apply to both sides, so they go by Dev's path.
 */

export type LayerKind = "instance" | "engine" | "preset";

type Layer = InstanceDefaults | SidedSettings | PresetSettings;

const PATHS = new Set<string>(SETTING_ROWS.map((row) => row.path));

function isPath(path: string): path is SettingPath {
  return PATHS.has(path);
}

function overrideValue(value: unknown): OverrideValue | undefined {
  return typeof value === "string" || typeof value === "number" || value === null
    ? value
    : undefined;
}

/** Where a layer's own key goes: its side's setting, or Dev's for one both sides share. */
function pathOf(kind: LayerKind, key: string): string {
  if (kind === "instance" && key === "threads") return "dev.threads";
  if (kind === "preset" && (key === "profile" || key === "threads")) return `dev.${key}`;
  return key;
}

/** A layer's values by path. */
export function fromLayer(kind: LayerKind, layer: Layer): Overrides {
  const values: Partial<Record<SettingPath, OverrideValue>> = {};
  const put = (path: string, value: unknown) => {
    const given = overrideValue(value);
    if (isPath(path) && given !== undefined) values[path] = given;
  };
  for (const [key, value] of Object.entries(layer)) {
    if ((key === "dev" || key === "base") && typeof value === "object" && value !== null) {
      for (const [name, sideValue] of Object.entries(value)) put(`${key}.${name}`, sideValue);
    } else {
      put(pathOf(kind, key), value);
    }
  }
  return values;
}

/** Values by path as the layer saves them; a value left out passes the lower one through. */
export function toLayer(kind: "instance", values: Overrides): InstanceDefaults;
export function toLayer(kind: "engine", values: Overrides): SidedSettings;
export function toLayer(kind: "preset", values: Overrides): PresetSettings;
export function toLayer(kind: LayerKind, values: Overrides): Layer {
  const { dev, base, ...testWide } = sidedSettings(values);
  if (kind === "engine") return sidedSettings(values);
  if (kind === "preset") return { ...testWide, ...dev };
  return dev?.threads === undefined ? testWide : { ...testWide, threads: dev.threads };
}

/** A setting a layer holds, as its editor lists it. */
export interface LayerRow {
  path: SettingPath;
  label: string;
  editor: Editor;
}

const PRESET_LABELS: Partial<Record<SettingPath, string>> = {
  "dev.profile": "Build profile",
  "dev.threads": "Threads",
};

/**
 * The settings a layer holds: the instance's and an Engine's for one test type; a
 * Preset's for either, since it applies to both.
 */
export function layerRows(kind: LayerKind, type: TestType): LayerRow[] {
  if (kind === "preset") {
    return SETTING_ROWS.filter((row) => !row.path.startsWith("base.")).map((row) => ({
      path: row.path,
      label: presetLabel(row),
      editor: row.editor,
    }));
  }
  const rows =
    kind === "instance"
      ? rowsOf(type).filter((row) => !row.path.endsWith(".profile") && row.path !== "base.threads")
      : rowsOf(type);
  return rows.map((row) => ({
    path: row.path,
    label: kind === "instance" && row.path === "dev.threads" ? "Threads" : labelOf(row, type),
    editor: editorOf(row, type),
  }));
}

function presetLabel(row: SettingRow): string {
  const label = PRESET_LABELS[row.path] ?? row.label;
  return row.types.includes("fixed_games") ? label : `${label} (SPRT)`;
}

/**
 * The setting a validation message on a saved layer names, by path, or the field it
 * names otherwise, such as a Preset's `name`.
 */
export function layerFieldOf(
  kind: LayerKind,
  loc: readonly (string | number)[],
): string | undefined {
  const [first, ...rest] = loc;
  if (first !== "body") return undefined;
  const inner = rest[0] === "settings" || rest[0] === "overrides" ? rest.slice(1) : rest;
  if (inner.length === 0) return undefined;
  return inner.length === 1 ? pathOf(kind, String(inner[0])) : inner.join(".");
}

/** The value a layer passes through where it gives none, and where it comes from. */
export interface Inherited {
  source: Source;
  label: string;
  value: OverrideValue;
}

/**
 * What an Engine's defaults pass through: the instance's value, its threads for both
 * sides, and the Engine's own default Build profile.
 */
export function engineInherited(
  path: SettingPath,
  instance: InstanceDefaults | undefined,
  defaultProfile: string,
): Inherited | undefined {
  if (path.endsWith(".profile")) {
    return { source: "engine", label: "Default profile", value: defaultProfile };
  }
  if (instance === undefined) return undefined;
  const value = fromLayer("instance", instance)[path.endsWith(".threads") ? "dev.threads" : path];
  return value === undefined ? undefined : { source: "instance", label: "Instance", value };
}

/** A clone as the New test form's inputs. */
export interface CloneInputs {
  type: TestType;
  sides: Sides;
  preset: string | null;
  edits: Edits;
  title: string;
  description: string;
}

/**
 * The form's inputs for a clone: its Revisions and typed Benches, and its Overrides as
 * edits of its type, even those of settings its type lacks, which wait unsent.
 */
export function cloneInputs(clone: TestClone): CloneInputs {
  const overrides = fromLayer("engine", clone.overrides);
  let edits: Edits = {};
  for (const row of SETTING_ROWS) {
    const value = overrides[row.path];
    if (value !== undefined) edits = withOverride(edits, row.path, clone.type, value);
  }
  const side = (cloned: TestClone["dev"]) => ({
    engine: cloned.engine,
    ref: cloned.ref ?? "",
    bench: cloned.bench === null ? "" : String(cloned.bench),
  });
  return {
    type: clone.type,
    sides: { dev: side(clone.dev), base: side(clone.base) },
    preset: clone.preset,
    edits,
    title: clone.title,
    description: clone.description,
  };
}

/** The original's value of a setting, if the clone's now differs from it. */
export function changedSince(
  original: TestClone["original"],
  path: string,
  current: JsonValue | null | undefined,
): { was: JsonValue | null } | undefined {
  if (current === undefined || !Object.hasOwn(original, path)) return undefined;
  const was = original[path] ?? null;
  return JSON.stringify(was) === JSON.stringify(current) ? undefined : { was };
}

/** The settings of a test of `type` its author overrode, even to the default's value. */
export function overriddenPaths(type: TestType, overrides: SidedSettings): Set<SettingPath> {
  const given = fromLayer("engine", overrides);
  return new Set(rowsOf(type).flatMap((row) => (given[row.path] === undefined ? [] : [row.path])));
}
