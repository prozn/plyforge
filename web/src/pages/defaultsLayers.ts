import type {
  ClonedSide,
  Engine,
  InstanceDefaults,
  JsonValue,
  PresetSettings,
  SidedSettings,
  Source,
  TestClone,
  TestType,
} from "@/api/generated/model";
import {
  ADJUDICATION_RULES,
  asParameters,
  atFormPaths,
  type Editor,
  type Edits,
  editorOf,
  labelOf,
  type Overrides,
  type OverrideValue,
  rowsOf,
  SETTING_ROWS,
  type SettingPath,
  SIDE_SETTING_ROWS,
  SIDE_SETTINGS,
  type Sides,
  sameValue,
  sidedSettings,
  withEngine,
  withOverride,
  withSide,
} from "./newTestForm";
import { TEST_TYPE_LABELS } from "./testLabels";

/**
 * The layers of the defaults stack people edit, and clones of tests, by the settings'
 * paths in the New test form (`tc`, `dev.threads`). The instance and Presets share one
 * default per setting for both sides, stored under Dev's path in the form.
 */

export type LayerKind = "instance" | "engine" | "preset";

type Layer = InstanceDefaults | SidedSettings | PresetSettings;

const PATHS = new Set<string>(SETTING_ROWS.map((row) => row.path));

function isPath(path: string): path is SettingPath {
  return PATHS.has(path);
}

function overrideValue(path: SettingPath, value: unknown): OverrideValue | undefined {
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean" ||
    value === null
  ) {
    return value;
  }
  if (path === "parameters") return asParameters(value);
  if (path === "resign") return ADJUDICATION_RULES.resign.parse(value);
  if (path === "draw") return ADJUDICATION_RULES.draw.parse(value);
  return undefined;
}

/** Whether a shared layer includes the side setting. */
function hasSharedSetting(kind: LayerKind, setting: { inInstance: boolean }): boolean {
  return kind === "preset" || (kind === "instance" && setting.inInstance);
}

/** Where a layer's own key goes: its side's setting, or Dev's for one both sides share. */
function pathOf(kind: LayerKind, key: string): string {
  const setting = SIDE_SETTING_ROWS.find((row) => row.path === row.sharedPath && row.key === key);
  return setting && hasSharedSetting(kind, setting) ? setting.sharedPath : key;
}

/** A layer's values by path. */
export function fromLayer(kind: LayerKind, layer: Layer): Overrides {
  const values: Partial<Record<SettingPath, OverrideValue>> = {};
  const put = (path: string, value: unknown) => {
    if (!isPath(path)) return;
    const given = overrideValue(path, value);
    if (given !== undefined) values[path] = given;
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
  const sided = sidedSettings(values);
  if (kind === "engine") return sided;
  const { dev, base, ...testWide } = sided;
  if (kind === "preset") return { ...testWide, ...dev };
  const instance: InstanceDefaults = testWide;
  for (const setting of SIDE_SETTINGS) {
    if (!setting.inInstance) continue;
    const value = dev?.[setting.key];
    if (value !== undefined) instance[setting.key] = value;
  }
  return instance;
}

/** A setting a layer holds, as its editor lists it. */
export interface LayerRow {
  path: SettingPath;
  label: string;
  editor: Editor;
  help?: string | undefined;
}

/**
 * The settings a layer holds: the instance's and an Engine's for one test type; a
 * Preset's for either, since it applies to both. An Engine's defaults never name a
 * Network: its default Network does.
 */
export function layerRows(kind: LayerKind, type: TestType): LayerRow[] {
  const rows = kind === "preset" ? SETTING_ROWS : rowsOf(type);
  return rows.flatMap((row) => {
    if (kind === "instance" && row.inInstance === false) return [];
    const side = SIDE_SETTING_ROWS.find((candidate) => candidate.path === row.path);
    if (kind === "engine" && side?.inEngine === false) return [];
    const shared = side && kind !== "engine" ? side : undefined;
    if (shared && (shared.path !== shared.sharedPath || !hasSharedSetting(kind, shared))) {
      return [];
    }

    const preset = kind === "preset";
    // A Preset applies to every type, so a setting of one type says which.
    const onlyType = row.types.length === 1 ? row.types[0] : undefined;
    const label = shared?.sharedLabel ?? (preset ? row.label : labelOf(row, type));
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
 * What an Engine's defaults pass through: the instance's values for both sides and
 * the Engine's own default Build profile.
 */
export function engineInherited(
  path: SettingPath,
  instance: InstanceDefaults | undefined,
  defaultProfile: string,
): Inherited | undefined {
  const side = SIDE_SETTING_ROWS.find((row) => row.path === path);
  if (side?.editor.kind === "profile") {
    return { source: "engine", label: "Default Build profile", value: defaultProfile };
  }
  if (instance === undefined) return undefined;
  if (side && !side.inInstance) return undefined;
  const value = fromLayer("instance", instance)[side?.sharedPath ?? path];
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
  // The original's settings by the form's paths.
  original: TestClone["original"];
}

/** A clone's Dev Engine: an SPSA test's one configuration's. */
export function clonedDev(clone: TestClone): ClonedSide | null {
  return clone.tuned ?? clone.dev;
}

/**
 * The form's inputs for a clone: its Revisions and typed Benches, and its Overrides as
 * edits of its type, even those of settings its type lacks, which wait unsent. An SPSA
 * test's one configuration opens as Dev, with Base following its Engine.
 */
export function cloneInputs(clone: TestClone): CloneInputs {
  // An SPSA test's per-side Overrides come without a side, as a Preset's do.
  const overrides = fromLayer(clone.type === "spsa" ? "preset" : "engine", clone.overrides);
  let edits: Edits = {};
  for (const row of SETTING_ROWS) {
    const value = overrides[row.path];
    if (value !== undefined) edits = withOverride(edits, row.path, clone.type, value);
  }
  const side = (cloned: ClonedSide | null) => ({
    engine: cloned?.engine ?? null,
    ref: cloned?.ref ?? "",
    bench: cloned?.bench == null ? "" : String(cloned.bench),
  });
  return {
    type: clone.type,
    sides: { dev: side(clonedDev(clone)), base: side(clone.base) },
    preset: clone.preset,
    edits,
    title: clone.title,
    description: clone.description,
    original: atFormPaths(clone.original, clone.type),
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
  base: ClonedEngine,
): { sides: Sides; edits: Edits; preset: string | null; notes: string[] } {
  // An SPSA test's Base follows its one Engine.
  let next = {
    sides: withSide(withSide(inputs.sides, "dev", { engine: dev.engine.slug }), "base", {
      engine: clone.base ? base.engine.slug : null,
    }),
    edits: inputs.edits,
  };
  let preset = clone.preset;
  const notes: string[] = [];
  if (!dev.same) {
    next = withEngine(next.sides, next.edits, "dev", dev.engine.slug);
    next.sides = withSide(next.sides, "dev", { bench: "" });
    preset = null;
    const was = clonedDev(clone)?.engine;
    notes.push(
      clone.base
        ? `Dev's Engine ${was} takes no new tests, so Dev plays ${dev.engine.name}.`
        : `The Engine ${was} takes no new tests, so the clone tunes ${dev.engine.name}.`,
    );
  } else if (preset !== null && !dev.engine.presets.some((p) => p.name === preset)) {
    notes.push(
      `${dev.engine.name} has no Preset called ${preset} any more, so the clone uses none.`,
    );
    preset = null;
  }
  if (clone.base && !base.same) {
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
export function overriddenPaths(type: TestType, overrides: SidedSettings): Set<SettingPath> {
  const given = fromLayer("engine", overrides);
  return new Set(rowsOf(type).flatMap((row) => (given[row.path] === undefined ? [] : [row.path])));
}
