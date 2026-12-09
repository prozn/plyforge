import type {
  Engine,
  InstanceDefaults,
  JsonValue,
  PresetSettings,
  SharedSettings,
  SidedSettings,
  Source,
  TestClone,
  TestOverrides,
  TestType,
} from "@/api/generated/model";
import {
  asParameters,
  type Editor,
  type Edits,
  editorOf,
  labelOf,
  type Overrides,
  type OverrideValue,
  rowsOf,
  SETTING_ROWS,
  type SettingPath,
  SHARED_SETTING_ROWS,
  SIDE_SETTING_ROWS,
  type Sides,
  sameValue,
  sharedSettings,
  sidedSettings,
  withEngine,
  withOverride,
  withSide,
} from "./newTestForm";
import { TEST_TYPE_LABELS } from "./testLabels";

/**
 * The layers of the defaults stack people edit, and clones of tests, by the settings'
 * paths in the New test form (`tc`, `threads`, `dev.threads`). The instance, Presets,
 * and SPSA Engine defaults share one value per setting for both sides under the flat
 * path (`threads`).
 */

export type LayerKind = "instance" | "engine" | "preset";

type Layer = InstanceDefaults | SidedSettings | SharedSettings | PresetSettings;

const PATHS = new Set<string>(SETTING_ROWS.map((row) => row.path));

function isPath(path: string): path is SettingPath {
  return PATHS.has(path);
}

function overrideValue(value: unknown): OverrideValue | undefined {
  return typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean" ||
    value === null
    ? value
    : asParameters(value);
}

/** A layer's values by path. */
export function fromLayer(_kind: LayerKind, layer: Layer): Overrides {
  const values: Partial<Record<SettingPath, OverrideValue>> = {};
  const put = (path: string, value: unknown) => {
    const given = overrideValue(value);
    if (isPath(path) && given !== undefined) values[path] = given;
  };
  for (const [key, value] of Object.entries(layer)) {
    if ((key === "dev" || key === "base") && typeof value === "object" && value !== null) {
      for (const [name, sideValue] of Object.entries(value)) put(`${key}.${name}`, sideValue);
    } else {
      put(key, value);
    }
  }
  return values;
}

/** Values by path as the layer saves them; a value left out passes the lower one through. */
export function toLayer(kind: "instance", values: Overrides): InstanceDefaults;
export function toLayer(kind: "engine", values: Overrides, type?: TestType): TestOverrides;
export function toLayer(kind: "preset", values: Overrides): PresetSettings;
export function toLayer(kind: LayerKind, values: Overrides, type?: TestType): Layer {
  if (kind === "engine") {
    return type === "spsa" ? sharedSettings(values) : sidedSettings(values);
  }
  const shared = sharedSettings(values);
  if (kind === "preset") return shared;
  const { profile: _, network: __, options: ___, parameters: ____, ...instance } = shared;
  return instance;
}

/** A setting a layer holds, as its editor lists it. */
export interface LayerRow {
  path: SettingPath;
  label: string;
  editor: Editor;
  help?: string | undefined;
}

const PER_SIDE_OR_SHARED_PATHS = new Set<string>([
  ...SIDE_SETTING_ROWS.map((row) => row.path),
  ...SHARED_SETTING_ROWS.map((row) => row.path),
]);

/**
 * The settings a layer holds: the instance's and an Engine's for one test type; a
 * Preset's for every type, since it applies to all of them. An Engine's defaults never
 * name a Network: its default Network does.
 */
export function layerRows(kind: LayerKind, type: TestType): LayerRow[] {
  const rows =
    kind === "preset"
      ? SETTING_ROWS
      : kind === "instance"
        ? [
            ...rowsOf(type).filter((row) => !PER_SIDE_OR_SHARED_PATHS.has(row.path)),
            ...SHARED_SETTING_ROWS,
          ]
        : rowsOf(type);
  return rows.flatMap((row) => {
    if (kind === "instance" && row.inInstance === false) return [];
    const side = SIDE_SETTING_ROWS.find((candidate) => candidate.path === row.path);
    const shared = SHARED_SETTING_ROWS.find((candidate) => candidate.path === row.path);
    if (kind === "preset" && side) return [];
    if (kind === "engine" && (side?.inEngine === false || shared?.inEngine === false)) return [];

    const preset = kind === "preset";
    // A Preset applies to every type, so a test-wide setting of one type says which.
    const onlyType = row.types.length === 1 && !shared ? row.types[0] : undefined;
    const label = preset ? row.label : labelOf(row, type);
    return [
      {
        path: row.path,
        label: preset && onlyType ? `${label} (${TEST_TYPE_LABELS[onlyType]})` : label,
        editor: preset ? row.editor : editorOf(row, type),
        help: row.help,
      },
    ];
  });
}

/**
 * The setting a validation message on a saved layer names, by path, or the field it
 * names otherwise, such as a Preset's `name`.
 */
export function layerFieldOf(
  _kind: LayerKind,
  loc: readonly (string | number)[],
): string | undefined {
  const [first, ...rest] = loc;
  if (first !== "body") return undefined;
  const inner = rest[0] === "settings" || rest[0] === "overrides" ? rest.slice(1) : rest;
  return inner.length === 0 ? undefined : inner.join(".");
}

/** The value a layer passes through where it gives none, and where it comes from. */
export interface Inherited {
  source: Source;
  label: string;
  value: OverrideValue;
}

/**
 * What an Engine's defaults pass through: the instance's values for both sides and
 * the Engine's own default Build profile.
 */
export function engineInherited(
  path: SettingPath,
  instance: InstanceDefaults | undefined,
  defaultProfile: string,
): Inherited | undefined {
  const side =
    SIDE_SETTING_ROWS.find((row) => row.path === path) ??
    SHARED_SETTING_ROWS.find((row) => row.path === path);
  if (side?.editor.kind === "profile") {
    return { source: "engine", label: "Default Build profile", value: defaultProfile };
  }
  if (instance === undefined) return undefined;
  if (side && !side.inInstance) return undefined;
  const value = fromLayer("instance", instance)[side?.key ?? path];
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
  const side = (cloned: { engine: string; ref: string | null; bench: number | null }) => ({
    engine: cloned.engine,
    ref: cloned.ref ?? "",
    bench: cloned.bench === null ? "" : String(cloned.bench),
  });
  const sides: Sides =
    clone.type === "spsa"
      ? { dev: side(clone), base: { engine: null, ref: "", bench: "" } }
      : { dev: side(clone.dev), base: side(clone.base) };
  return {
    type: clone.type,
    sides,
    preset: clone.preset,
    edits,
    title: clone.title,
    description: clone.description,
  };
}

/**
 * The Engine a clone's side plays, once looked up: `same` when it is the original's,
 * perhaps renamed since, and not when the original's takes no new tests and another
 * stands in.
 */
export interface ClonedEngine {
  engine: Engine;
  same: boolean;
}

/**
 * A clone's inputs once its Engines are known. A side whose Engine is replaced starts
 * as picking the other Engine would: without the old Engine's Bench, Build profile
 * Override and, for Base, Revision; Dev's Preset goes with its Engine. A Preset deleted
 * since is dropped, so the clone resolves and shows what differs. `notes` says what
 * changed.
 */
export function settleClone(
  clone: TestClone,
  inputs: Pick<CloneInputs, "sides" | "edits">,
  dev: ClonedEngine,
  base?: ClonedEngine,
): { sides: Sides; edits: Edits; preset: string | null; notes: string[] } {
  let next = {
    sides: withSide(
      base ? withSide(inputs.sides, "base", { engine: base.engine.slug }) : inputs.sides,
      "dev",
      { engine: dev.engine.slug },
    ),
    edits: inputs.edits,
  };
  let preset = clone.preset;
  const notes: string[] = [];
  if (!dev.same) {
    next = withEngine(next.sides, next.edits, "dev", dev.engine.slug);
    next.sides = withSide(next.sides, "dev", { bench: "" });
    preset = null;
    const oldEngine = clone.type === "spsa" ? clone.engine : clone.dev.engine;
    const prefix = clone.type === "spsa" ? `Engine ${oldEngine}` : `Dev's Engine ${oldEngine}`;
    const target = clone.type === "spsa" ? "this test plays" : "Dev plays";
    notes.push(`${prefix} takes no new tests, so ${target} ${dev.engine.name}.`);
  } else if (preset !== null && !dev.engine.presets.some((p) => p.name === preset)) {
    notes.push(
      `${dev.engine.name} has no Preset called ${preset} any more, so the clone uses none.`,
    );
    preset = null;
  }
  if (clone.type !== "spsa" && base && !base.same) {
    next = withEngine(next.sides, next.edits, "base", base.engine.slug);
    notes.push(
      `Base's Engine ${clone.base.engine} takes no new tests, so Base plays ${base.engine.name}.`,
    );
  }
  return { ...next, preset, notes };
}

/** The original's value of a setting, if the clone's now differs from it. */
export function changedSince(
  original: TestClone["original"],
  path: string,
  current: JsonValue | null | undefined,
): { was: JsonValue | null } | undefined {
  if (current === undefined || !Object.hasOwn(original, path)) return undefined;
  const was = original[path] ?? null;
  return sameValue(was, current) ? undefined : { was };
}

/** The settings of a test of `type` its author overrode, even to the default's value. */
export function overriddenPaths(type: TestType, overrides: TestOverrides): Set<SettingPath> {
  const given = fromLayer("engine", overrides);
  return new Set(rowsOf(type).flatMap((row) => (given[row.path] === undefined ? [] : [row.path])));
}
