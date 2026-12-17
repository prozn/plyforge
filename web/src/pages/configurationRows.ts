// The rows of the test page's Dev | Base comparison: what each side plays with.
import type { Test } from "@/api/generated/model";
import { shortSha } from "./Field";
import { type FormSettingPath, SIDE_SETTING_ROWS, SIDE_SETTINGS } from "./testSettings";

/** A setting a value shows, whose source marks it as an Override or edited. */
export type ConfigPath = FormSettingPath | "base.ref";

/** One side's value of a setting. */
export interface SideValue {
  value: string;
  paths: ConfigPath[];
  testId?: string;
}

/** A setting as each side plays it. */
export interface SideRow {
  term: string;
  dev: SideValue | undefined;
  /** Undefined for an SPSA test, whose Tuned configuration plays both sides. */
  base: SideValue | undefined;
  /** Whether Dev plays it differently from Base. */
  differs: boolean;
}

function benchLabel(bench: number | null): string {
  return bench === null ? "From the first worker" : bench.toLocaleString();
}

/**
 * The Engine (only when the sides differ), Revision, Bench and each per-side setting,
 * Dev beside Base. An SPSA test has its Tuned configuration alone.
 */
export function sideRows(test: Test): SideRow[] {
  const spsa = test.type === "spsa";
  const row = (
    term: string,
    dev: SideValue | undefined,
    base: SideValue | undefined,
    // What tells the sides apart, when it isn't the shown value.
    keys?: [string, string],
  ): SideRow => {
    const shownBase = spsa ? undefined : base;
    const [devKey, baseKey] = keys ?? [dev?.value, base?.value];
    return { term, dev, base: shownBase, differs: !spsa && devKey !== baseKey };
  };
  const revision = (side: Test["dev"]) => `${side.ref} (${shortSha(side.sha)})`;
  const rows: SideRow[] = [];
  if (!spsa && test.engine !== test.base_engine) {
    rows.push(
      row("Engine", { value: test.engine, paths: [] }, { value: test.base_engine, paths: [] }),
    );
  }
  rows.push(
    row(
      "Revision",
      { value: revision(test.dev), paths: [], testId: "dev-revision" },
      { value: revision(test.base), paths: ["base.ref"], testId: "base-revision" },
      [test.dev.sha, test.base.sha],
    ),
    row(
      "Bench",
      { value: benchLabel(test.dev.bench), paths: [] },
      { value: benchLabel(test.base.bench), paths: [] },
    ),
  );
  for (const setting of SIDE_SETTINGS) {
    const value = (side: "dev" | "base"): SideValue | undefined => {
      const shown = SIDE_SETTING_ROWS.find(
        (candidate) => candidate.side === side && candidate.key === setting.key,
      )?.reportRow(test);
      return shown && { value: shown.value, paths: shown.paths };
    };
    const dev = value("dev");
    const base = value("base");
    if (dev || (!spsa && base)) rows.push(row(setting.sharedLabel, dev, base));
  }
  return rows;
}
