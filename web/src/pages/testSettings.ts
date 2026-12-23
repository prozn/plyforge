import {
  type DrawAdjudication,
  EloModel,
  type JsonValue,
  ParameterKind,
  type ResignAdjudication,
  ScaleMethod,
  type SettingPath,
  type SidedSettings,
  type SideSettings,
  type SpsaParameter,
  type Test,
  type TestNetwork,
  type TestType,
  type User,
} from "@/api/generated/model";
import { SCALE_METHOD_LABELS } from "./engineSettings";
import { type FileState, shortHash } from "./fileLabels";
import { bookLabel, moderates, networkLabel } from "./testLabels";

/**
 * The shared registry of test settings: every test-wide and per-side setting the defaults
 * stack resolves, with its parsing, display formatting, audit-log label/formatting,
 * TestReport snapshot mapping, and inline editor specification.
 */

export type Side = "dev" | "base";

export type Group = "Time & games" | "Statistics" | "SPSA" | "Scheduling" | "Rules" | "Per side";

type Choice = { value: string; label: string };

export interface NumberFieldSpec {
  key: string;
  label: string;
  errorLabel: string;
  ariaLabel: string;
  placeholder: string;
  width: string;
  autoFocus?: boolean;
}

export interface CheckboxFieldSpec {
  key: string;
  label: string;
  ariaLabel: string;
}

export interface StructuredEditorSpec {
  kind: "structured";
  fields: readonly NumberFieldSpec[];
  checkbox?: CheckboxFieldSpec;
  missingError: string;
  read: (initial: unknown) => { numbers: Record<string, string>; checked: boolean };
  build: (numbers: Record<string, number>, checked: boolean) => OverrideValue | undefined;
  errorLabel: (key: string) => string | undefined;
}

/**
 * How a setting is edited: free text, a number, one of a few values, on or off, a
 * side's Build profile, a live Book or none, a live Network of the side's Engine or
 * none, a number that may also be explicitly none
 * (`null`), as an SPRT's maximum games is "no maximum", an SPSA test's parameters,
 * or a structured object with numeric fields and an optional checkbox.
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
  | StructuredEditorSpec;

export type OverrideValue =
  string | number | boolean | null | SpsaParameter[] | ResignAdjudication | DrawAdjudication;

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

export interface FormatContext {
  books: FileNames;
  networks: FileNames;
}

const EMPTY_FORMAT_CONTEXT: FormatContext = { books: NO_FILES, networks: NO_FILES };

export type ReportSection = "time" | "scaling" | "rules" | "sides" | "scheduling";

export interface ReportRow {
  term: string;
  value: string;
  testId?: string;
  paths: [FormSettingPath];
}

interface SettingDef {
  // A path the server keys settings by, so a row can't name one it doesn't.
  path: SettingPath;
  label: string;
  group: Group;
  types: readonly TestType[];
  editor: Editor;
  // False for a setting the instance's defaults never give.
  inInstance?: boolean;
  // More on the setting, shown on hovering its label.
  help?: string;
  // Only approvers may change it, in a draft, a live test or a layer of the defaults.
  approversOnly?: boolean;
  // How the audit log names this setting mid-sentence.
  auditLabel: string;
  // Validates and narrows a raw value for this setting (used by layers and drafts).
  parse: (value: unknown) => OverrideValue | undefined;
  // Custom display formatting for the settings list and stack hover.
  format?: (value: unknown, ctx: FormatContext) => string | undefined;
  // Custom audit-log value formatting (falls back to default audit text when undefined).
  auditFormat?: (value: unknown) => string | undefined;
  reportSection?: ReportSection;
  reportRow?: (test: Test) => ReportRow | undefined;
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

function parseString(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

function parseNullableString(value: unknown): string | null | undefined {
  return typeof value === "string" || value === null ? value : undefined;
}

function parseNumber(value: unknown): number | undefined {
  return typeof value === "number" ? value : undefined;
}

function parseNullableNumber(value: unknown): number | null | undefined {
  return value === null || typeof value === "number" ? value : undefined;
}

function parseBoolean(value: unknown): boolean | undefined {
  return typeof value === "boolean" ? value : undefined;
}

function parseEnum<T extends string>(values: Record<string, T>): (value: unknown) => T | undefined {
  const allowed = Object.values(values);
  return (value) => allowed.find((candidate) => candidate === value);
}

function parseNullable<T>(
  parse: (value: unknown) => T | undefined,
): (value: unknown) => T | null | undefined {
  return (value) => (value === null ? null : parse(value));
}

/** Whether `value` is a JSON object. */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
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
function asResign(value: unknown): ResignAdjudication | undefined {
  if (!isRecord(value)) return undefined;
  const { move_count, score, two_sided } = value;
  if (typeof move_count !== "number" || typeof score !== "number") return undefined;
  if (two_sided !== undefined && typeof two_sided !== "boolean") return undefined;
  return { move_count, score, two_sided: two_sided ?? false };
}

/** A layer's value as draw adjudication, if it has its fields. */
function asDraw(value: unknown): DrawAdjudication | undefined {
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

function formatResign(rule: ResignAdjudication): string {
  return `${movesLabel(rule.move_count)}, ${rule.score} cp${rule.two_sided ? ", two-sided" : ""}`;
}

function formatDraw(rule: DrawAdjudication): string {
  return `move ${rule.move_number}, ${movesLabel(rule.move_count)}, ${rule.score} cp`;
}

function formatSyzygy(pieces: number): string {
  return `${pieces}-piece`;
}

function ruleFormatters<T>(parse: (value: unknown) => T | undefined, format: (rule: T) => string) {
  const formatParsed = (value: unknown): string | undefined => {
    const rule = parse(value);
    return rule && format(rule);
  };
  return {
    format: (value: unknown): string | undefined => (value === null ? "Off" : formatParsed(value)),
    auditFormat: formatParsed,
  };
}

function structuredEditor(
  spec: Omit<StructuredEditorSpec, "kind" | "errorLabel">,
): StructuredEditorSpec {
  const labels = new Map<string, string>([
    ...spec.fields.map((field) => [field.key, field.errorLabel] as const),
    ...(spec.checkbox ? ([[spec.checkbox.key, spec.checkbox.label]] as const) : []),
  ]);
  return {
    kind: "structured",
    ...spec,
    errorLabel: (key) => labels.get(key),
  };
}

type SideKey = keyof SideSettings;

function sideSetting<
  K extends SideKey,
  E extends "profile" | "network" | "number" | "text",
  InInstance extends boolean,
  InEngine extends boolean,
>(spec: {
  key: K;
  sharedLabel: string;
  label: string;
  auditLabel: string;
  editor: E;
  inInstance: InInstance;
  inEngine: InEngine;
  parse: (value: unknown) => SideSettings[K];
  format?: (value: unknown, ctx: FormatContext) => string | undefined;
  auditFormat?: (value: unknown) => string | undefined;
  reportFormat?: (value: NonNullable<Test[`dev_${K}`] | Test[`base_${K}`]>) => string;
}) {
  return {
    ...spec,
    write(side: SideSettings, value: unknown) {
      const parsed = spec.parse(value);
      if (parsed !== undefined) side[spec.key] = parsed;
    },
    formatReport(
      test: Test,
      side: Side,
      row: Pick<SettingDef, "editor" | "group" | "format">,
    ): string | undefined {
      const value = side === "dev" ? test[`dev_${spec.key}`] : test[`base_${spec.key}`];
      if (value == null) return undefined;
      return spec.reportFormat
        ? spec.reportFormat(value)
        : formatRow(row, value, EMPTY_FORMAT_CONTEXT);
    },
  };
}

// Each side's settings. `inEngine` is false for one an Engine's defaults never give: its
// default Network is chosen among its Networks.
export const SIDE_SETTINGS = [
  sideSetting({
    key: "profile",
    sharedLabel: "Build profile",
    label: "Build profile",
    auditLabel: "Build profile",
    editor: "profile",
    inInstance: false,
    inEngine: true,
    parse: parseString,
  }),
  sideSetting({
    key: "network",
    sharedLabel: "Network",
    label: "Network",
    auditLabel: "Network",
    editor: "network",
    inInstance: false,
    inEngine: false,
    parse: parseNullableString,
    format: (value, { networks }) =>
      typeof value === "string" ? fileNameOf(value, networks) : "No Network",
    auditFormat: (value) => (typeof value === "string" ? shortHash(value) : undefined),
    reportFormat: (value: TestNetwork) => networkLabel(value),
  }),
  sideSetting({
    key: "threads",
    sharedLabel: "Threads",
    label: "threads",
    auditLabel: "threads",
    editor: "number",
    inInstance: true,
    inEngine: true,
    parse: parseNumber,
  }),
  sideSetting({
    key: "hash",
    sharedLabel: "Hash",
    label: "Hash",
    auditLabel: "Hash",
    editor: "number",
    inInstance: true,
    inEngine: true,
    parse: parseNumber,
  }),
  sideSetting({
    key: "options",
    sharedLabel: "Extra UCI options",
    label: "extra UCI options",
    auditLabel: "extra UCI options",
    editor: "text",
    inInstance: false,
    inEngine: true,
    parse: parseString,
  }),
] as const;

export const SIDE_SETTING_ROWS = (["dev", "base"] as const).flatMap((side) =>
  SIDE_SETTINGS.map((setting) => {
    const path = `${side}.${setting.key}` as const;
    const snapshotKey = `${side}_${setting.key}` as const;
    const label = `${side === "dev" ? "Dev" : "Base"} ${setting.label}`;
    const editor = { kind: setting.editor, allowBlank: setting.key === "options" };
    const group = "Per side" as const;
    const row = {
      ...setting,
      side,
      editor,
      help:
        setting.key === "options"
          ? "Space-separated name=value options; quote names or values containing spaces. Replaces the whole field. Blank means no extra options; reset to inherit. Threads, Hash and Syzygy are set separately."
          : undefined,
      sharedPath: `dev.${setting.key}` as const,
      path,
      snapshotKey,
      label,
      auditLabel: `${side === "dev" ? "Dev" : "Base"} ${setting.auditLabel}`,
      group,
      // An SPSA test's one configuration is Dev's.
      types: side === "dev" ? ALL : GAMES,
      reportSection: "sides" as const,
    };
    return {
      ...row,
      reportRow(test: Test): ReportRow | undefined {
        const shown = setting.formatReport(test, side, row);
        return shown === undefined ? undefined : { term: label, value: shown, paths: [path] };
      },
    };
  }),
);

type TestWideKey = Exclude<keyof SidedSettings, "dev" | "base">;

interface TestReportSpec<S extends keyof Test> {
  snapshotKey: S;
  section: Exclude<ReportSection, "sides">;
  term?: string;
  testId?: string;
  format?: (value: Test[S]) => string;
}

function testWideSetting<K extends TestWideKey, S extends keyof Test = keyof Test>(spec: {
  path: K;
  label: string;
  group: Group;
  types: readonly TestType[];
  editor: Editor;
  inInstance?: boolean;
  help?: string;
  approversOnly?: boolean;
  auditLabel: string;
  parse: (value: unknown) => SidedSettings[K];
  format?: (value: unknown, ctx: FormatContext) => string | undefined;
  auditFormat?: (value: unknown) => string | undefined;
  report?: TestReportSpec<S>;
}) {
  const { report } = spec;
  return {
    ...spec,
    write(sent: SidedSettings, value: unknown) {
      const parsed = spec.parse(value);
      if (parsed !== undefined) sent[spec.path] = parsed;
    },
    reportSection: report?.section,
    reportRow: report
      ? (test: Test): ReportRow | undefined => {
          if (!spec.types.includes(test.type)) return undefined;
          const raw = test[report.snapshotKey];
          const value = report.format
            ? report.format(raw)
            : formatRow(spec, raw, EMPTY_FORMAT_CONTEXT);
          return {
            term: report.term ?? labelForType(spec.path, spec.label, test.type),
            value,
            ...(report.testId !== undefined && { testId: report.testId }),
            paths: [spec.path],
          };
        }
      : undefined,
  };
}

// Every test-wide setting, in the order the form lists it.
const TEST_WIDE_ROWS = [
  testWideSetting({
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
    auditLabel: "time control",
    parse: parseString,
    report: { snapshotKey: "tc", section: "time" },
  }),
  testWideSetting({
    path: "games",
    label: "Games",
    group: "Time & games",
    types: GAMES,
    editor: { kind: "nullable", none: "no maximum" },
    auditLabel: "games",
    parse: parseNullableNumber,
    report: {
      snapshotKey: "games",
      section: "rules",
      format: (value) => value?.toLocaleString() ?? "None",
    },
  }),
  testWideSetting({
    path: "elo0",
    label: "Elo0",
    group: "Statistics",
    types: SPRT,
    editor: { kind: "number" },
    auditLabel: "Elo0",
    parse: parseNumber,
  }),
  testWideSetting({
    path: "elo1",
    label: "Elo1",
    group: "Statistics",
    types: SPRT,
    editor: { kind: "number" },
    auditLabel: "Elo1",
    parse: parseNumber,
  }),
  testWideSetting({
    path: "elo_model",
    label: "Bounds in",
    group: "Statistics",
    types: SPRT,
    editor: {
      kind: "choice",
      choices: Object.values(EloModel).map((m) => ({ value: m, label: ELO_MODEL_LABELS[m] })),
    },
    auditLabel: "Elo model",
    parse: parseEnum(EloModel),
  }),
  testWideSetting({
    path: "alpha",
    label: "α",
    group: "Statistics",
    types: SPRT,
    editor: { kind: "number" },
    auditLabel: "α",
    parse: parseNumber,
  }),
  testWideSetting({
    path: "beta",
    label: "β",
    group: "Statistics",
    types: SPRT,
    editor: { kind: "number" },
    auditLabel: "β",
    parse: parseNumber,
  }),
  testWideSetting({
    path: "iterations",
    label: "Iterations",
    group: "Time & games",
    types: SPSA,
    editor: { kind: "number" },
    auditLabel: "iterations",
    parse: parseNumber,
  }),
  testWideSetting({
    path: "parameters",
    label: "Parameters",
    group: "SPSA",
    types: SPSA,
    editor: { kind: "parameters" },
    // An Engine's own: the instance has no parameters to tune.
    inInstance: false,
    auditLabel: "parameters",
    parse: asParameters,
    format: (value) =>
      asParameters(value)
        ?.map((p) => p.name)
        .join(", "),
  }),
  testWideSetting({
    path: "spsa_alpha",
    label: "α",
    group: "SPSA",
    types: SPSA,
    editor: { kind: "number" },
    auditLabel: "SPSA α",
    parse: parseNumber,
  }),
  testWideSetting({
    path: "spsa_gamma",
    label: "γ",
    group: "SPSA",
    types: SPSA,
    editor: { kind: "number" },
    auditLabel: "SPSA γ",
    parse: parseNumber,
  }),
  testWideSetting({
    path: "a_ratio",
    label: "A-ratio",
    group: "SPSA",
    types: SPSA,
    editor: { kind: "number" },
    auditLabel: "A-ratio",
    parse: parseNumber,
  }),
  testWideSetting({
    path: "pairs_per_perturbation",
    label: "Pairs per Perturbation",
    group: "SPSA",
    types: SPSA,
    // The size is the server's AUTOMATIC_PAIRS_PER_PERTURBATION, in `tuning.py`.
    editor: { kind: "nullable", none: "automatic (8 pairs)" },
    auditLabel: "Pairs per Perturbation",
    parse: parseNullableNumber,
  }),
  testWideSetting({
    path: "priority",
    label: "Priority",
    group: "Scheduling",
    types: ALL,
    editor: { kind: "number" },
    approversOnly: true,
    auditLabel: "priority",
    parse: parseNumber,
    report: { snapshotKey: "priority", section: "scheduling", testId: "priority" },
  }),
  testWideSetting({
    path: "throughput",
    label: "Throughput",
    group: "Scheduling",
    types: ALL,
    editor: { kind: "number" },
    approversOnly: true,
    auditLabel: "throughput",
    parse: parseNumber,
    report: { snapshotKey: "throughput", section: "scheduling", testId: "throughput" },
  }),
  testWideSetting({
    path: "scale_method",
    label: "Scale by",
    group: "Scheduling",
    types: ALL,
    editor: {
      kind: "choice",
      choices: Object.values(ScaleMethod).map((m) => ({ value: m, label: SCALE_METHOD_LABELS[m] })),
    },
    auditLabel: "scale method",
    parse: parseEnum(ScaleMethod),
    report: { snapshotKey: "scale_method", section: "scaling", term: "Scaled by" },
  }),
  testWideSetting({
    path: "syzygy",
    label: "Syzygy tables",
    group: "Rules",
    types: ALL,
    editor: { kind: "nullable", none: "none" },
    auditLabel: "Syzygy tables",
    parse: parseNullableNumber,
    format: (value) => (typeof value === "number" ? formatSyzygy(value) : undefined),
    report: {
      snapshotKey: "syzygy",
      section: "rules",
      term: "Syzygy",
      format: (value) => (value === null ? "None" : formatSyzygy(value)),
    },
  }),
  testWideSetting({
    path: "resign",
    label: "Resign adjudication",
    group: "Rules",
    types: ALL,
    editor: structuredEditor({
      fields: [
        {
          key: "move_count",
          label: "Moves",
          errorLabel: "Move count",
          ariaLabel: "Resign move count",
          placeholder: "3",
          width: "w-20",
          autoFocus: true,
        },
        {
          key: "score",
          label: "Score (cp)",
          errorLabel: "Score",
          ariaLabel: "Resign score",
          placeholder: "600",
          width: "w-24",
        },
      ],
      checkbox: { key: "two_sided", label: "Two-sided", ariaLabel: "Resign two-sided" },
      missingError: "Enter a consecutive move count and score threshold.",
      read: (initial) => {
        const start = asResign(initial);
        return {
          numbers: {
            move_count: start ? String(start.move_count) : "",
            score: start ? String(start.score) : "",
          },
          checked: start?.two_sided ?? false,
        };
      },
      build: (numbers, checked) => {
        const { move_count, score } = numbers;
        if (move_count === undefined || score === undefined) return undefined;
        return { move_count, score, two_sided: checked };
      },
    }),
    help: "fastchess -resign: adjudicate a loss when evaluation stays at or below -score cp for move_count consecutive moves (both sides if two-sided).",
    auditLabel: "resign adjudication",
    parse: parseNullable(asResign),
    ...ruleFormatters(asResign, formatResign),
    report: { snapshotKey: "resign", section: "rules", term: "Resign", testId: "resign" },
  }),
  testWideSetting({
    path: "draw",
    label: "Draw adjudication",
    group: "Rules",
    types: ALL,
    editor: structuredEditor({
      fields: [
        {
          key: "move_number",
          label: "Move #",
          errorLabel: "Move number",
          ariaLabel: "Draw starting move number",
          placeholder: "34",
          width: "w-20",
          autoFocus: true,
        },
        {
          key: "move_count",
          label: "Moves",
          errorLabel: "Move count",
          ariaLabel: "Draw move count",
          placeholder: "8",
          width: "w-20",
        },
        {
          key: "score",
          label: "Score (cp)",
          errorLabel: "Score",
          ariaLabel: "Draw score",
          placeholder: "20",
          width: "w-24",
        },
      ],
      missingError: "Enter a starting move number, consecutive move count, and score threshold.",
      read: (initial) => {
        const start = asDraw(initial);
        return {
          numbers: {
            move_number: start ? String(start.move_number) : "",
            move_count: start ? String(start.move_count) : "",
            score: start ? String(start.score) : "",
          },
          checked: false,
        };
      },
      build: (numbers) => {
        const { move_number, move_count, score } = numbers;
        if (move_number === undefined || move_count === undefined || score === undefined) {
          return undefined;
        }
        return { move_number, move_count, score };
      },
    }),
    help: "fastchess -draw: adjudicate a draw from move_number onward when both sides' evaluations stay within score cp of 0 for move_count consecutive moves.",
    auditLabel: "draw adjudication",
    parse: parseNullable(asDraw),
    ...ruleFormatters(asDraw, formatDraw),
    report: { snapshotKey: "draw", section: "rules", term: "Draw", testId: "draw" },
  }),
  testWideSetting({
    path: "book",
    label: "Book",
    group: "Rules",
    types: ALL,
    editor: { kind: "book" },
    auditLabel: "Book",
    parse: parseNullableString,
    format: (value, { books }) =>
      typeof value === "string" ? fileNameOf(value, books) : "No Book",
    auditFormat: (value) => (typeof value === "string" ? shortHash(value) : undefined),
    report: { snapshotKey: "book", section: "rules", testId: "book", format: bookLabel },
  }),
  testWideSetting({
    path: "save_pgns",
    label: "Save PGNs",
    group: "Rules",
    types: ALL,
    editor: { kind: "switch" },
    auditLabel: "Save PGNs",
    parse: parseBoolean,
    report: { snapshotKey: "save_pgns", section: "rules" },
  }),
] as const;

// Every setting the form shows, in the order it lists them.
const ROWS = [...TEST_WIDE_ROWS, ...SIDE_SETTING_ROWS] as const satisfies readonly SettingDef[];

/**
 * A setting by its path in the form: `tc`, or `dev.threads` for a side's. The server's
 * `SettingPath` also has an SPSA test's paths without a side (`threads`) and `base.ref`.
 */
export type FormSettingPath = (typeof ROWS)[number]["path"];

export interface SettingRow extends SettingDef {
  path: FormSettingPath;
}

/**
 * The Overrides of a draft of one type, by path. A path that is present is an Override,
 * whatever its value, even one equal to the default; `null` is an explicit none, such as
 * "no maximum".
 */
export type Overrides = Readonly<Partial<Record<FormSettingPath, OverrideValue>>>;

export const SETTING_ROWS: readonly SettingRow[] = ROWS;

export const SETTING_BY_PATH: ReadonlyMap<string, SettingRow> = new Map(
  SETTING_ROWS.map((row) => [row.path, row]),
);

const APPROVERS_ONLY: ReadonlySet<string> = new Set(
  SETTING_ROWS.filter((row) => row.approversOnly).map((row) => row.path),
);
const NONE: ReadonlySet<string> = new Set();

/**
 * The settings the viewer may see but not change, in a draft or at any layer of the
 * defaults: the approvers' own, priority and throughput, unless they are one. All of
 * them for a visitor who isn't signed in.
 */
export function lockedSettings(viewer: Pick<User, "role"> | null): ReadonlySet<string> {
  return viewer !== null && moderates(viewer) ? NONE : APPROVERS_ONLY;
}

const AUDIT_FORMATTERS: ReadonlyMap<string, (value: unknown) => string | undefined> = new Map([
  ...SETTING_ROWS.flatMap((row) =>
    row.auditFormat ? ([[row.path, row.auditFormat]] as const) : [],
  ),
  ...SIDE_SETTINGS.flatMap((setting) =>
    setting.auditFormat ? ([[setting.key, setting.auditFormat]] as const) : [],
  ),
]);

/** Audit-log labels for every test setting (test-wide, sided, and shared per-side). */
export const TEST_SETTING_AUDIT_LABELS: Readonly<Record<string, string>> = Object.fromEntries([
  ...SETTING_ROWS.map((row) => [row.path, row.auditLabel] as const),
  ...SIDE_SETTINGS.map((setting) => [setting.key, setting.auditLabel] as const),
]);

/** Custom audit-log formatting for a test setting value, or undefined to use the default. */
export function formatAuditSettingValue(key: string, value: unknown): string | undefined {
  if (value === null || value === undefined) return undefined;
  return AUDIT_FORMATTERS.get(key)?.(value);
}

/** Validates and narrows a raw value for `path`, or undefined if it doesn't match. */
export function parseSettingValue(
  path: FormSettingPath,
  value: unknown,
): OverrideValue | undefined {
  return SETTING_BY_PATH.get(path)?.parse(value);
}

/** The Configuration rows of a test report for one section, driven by the setting registry. */
export function reportRows(test: Test, section: ReportSection): ReportRow[] {
  return SETTING_ROWS.flatMap((row) => {
    if (row.reportSection !== section || !row.reportRow) return [];
    const built = row.reportRow(test);
    return built ? [built] : [];
  });
}

function labelForType(path: FormSettingPath, label: string, type: TestType): string {
  if (type === "spsa") {
    const side = SIDE_SETTING_ROWS.find((candidate) => candidate.path === path);
    if (side) return side.sharedLabel;
  }
  return path === "games" && type === "sprt" ? "Maximum games" : label;
}

/** The settings a test of `type` has. */
export function rowsOf(type: TestType): SettingRow[] {
  return SETTING_ROWS.filter((row) => row.types.includes(type));
}

/**
 * A setting's label as the form shows it, such as "Maximum games" for an SPRT, or
 * "Threads" for an SPSA test's one configuration.
 */
export function labelOf(row: SettingRow, type: TestType): string {
  return labelForType(row.path, row.label, type);
}

/** A group's heading as the form shows it: an SPSA test has one configuration. */
export function groupLabel(group: Group, type: TestType): string {
  return group === "Per side" && type === "spsa" ? "Tuned configuration" : group;
}

/** How the form edits a setting of a test of `type`: only an SPRT may have no maximum. */
export function editorOf(row: SettingRow, type: TestType): Editor {
  return row.path === "games" && type !== "sprt" ? { kind: "number" } : row.editor;
}

/** Whether a setting is a side's Network. */
export function isNetworkPath(path: FormSettingPath): path is "dev.network" | "base.network" {
  return path === "dev.network" || path === "base.network";
}

function sideOf(overrides: Overrides, side: Side): SideSettings | undefined {
  const values: SideSettings = {};
  for (const setting of SIDE_SETTINGS) {
    setting.write(values, overrides[`${side}.${setting.key}`]);
  }
  return Object.keys(values).length > 0 ? values : undefined;
}

/** Values by path as a layer's settings: test-wide ones, and each side's. */
export function sidedSettings(given: Overrides): SidedSettings {
  const sent: SidedSettings = {};
  for (const row of TEST_WIDE_ROWS) {
    row.write(sent, given[row.path]);
  }
  const dev = sideOf(given, "dev");
  const base = sideOf(given, "base");
  if (dev !== undefined) sent.dev = dev;
  if (base !== undefined) sent.base = base;
  return sent;
}

function formatRow(
  row: Pick<SettingDef, "editor" | "group" | "format"> | undefined,
  value: unknown,
  ctx: FormatContext,
): string {
  if (value === undefined) return "–";
  const custom = row?.format?.(value, ctx);
  if (custom !== undefined) return custom;
  if (value === null) {
    if (row?.editor.kind === "nullable") return row.editor.none;
    return row?.group === "Per side" && row.editor.kind === "number" ? "engine default" : "–";
  }
  if (row?.editor.kind === "text" && row.editor.allowBlank && value === "") return "None";
  if (typeof value === "boolean") return value ? "On" : "Off";
  if (row?.editor.kind === "choice") {
    const choice = row.editor.choices.find((c) => c.value === value);
    if (choice) return choice.label;
  }
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

/**
 * A setting's value as the settings list shows it, naming a Book from `books` and a
 * side's Network from `networks`, its Engine's.
 */
export function formatValue(
  path: FormSettingPath,
  value: JsonValue | null | undefined,
  books: FileNames = NO_FILES,
  networks: FileNames = NO_FILES,
): string {
  return formatRow(SETTING_BY_PATH.get(path), value, { books, networks });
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
