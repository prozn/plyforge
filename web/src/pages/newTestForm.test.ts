import { describe, expect, it } from "vitest";
import { ApiProblem } from "@/api/fetcher";
import type { SettingLayer } from "@/api/generated/model";
import {
  applicableOverrides,
  BLANK_SIDES,
  defaultLayer,
  draftOverrides,
  draftSide,
  type Editing,
  editorOf,
  fieldErrors,
  formatValue,
  parseEdit,
  SETTING_ROWS,
  sourceTag,
  splitRows,
  stackTitle,
  withEngine,
  withOverride,
  withoutOverride,
} from "./newTestForm";

const instance: SettingLayer = {
  source: "instance",
  label: "Instance",
  value: "10+0.1",
  applied: true,
};
const engine: SettingLayer = {
  source: "engine",
  label: "Stockfish",
  value: "20+0.2",
  applied: true,
};
const preset: SettingLayer = { source: "preset", label: "LTC", value: "60+0.6", applied: true };

describe("source tags", () => {
  it("name the layer a setting comes from", () => {
    expect(sourceTag([instance], false)).toEqual({ source: "instance", text: "Instance" });
    expect(sourceTag([instance, engine], false)).toEqual({ source: "engine", text: "Stockfish" });
    expect(sourceTag([instance, engine, preset], false)).toEqual({ source: "preset", text: "LTC" });
  });

  it("pass over a Preset's Build profile that the side's Engine lacks", () => {
    const skipped = { ...preset, value: "tune", applied: false };
    expect(sourceTag([instance, engine, skipped], false)).toEqual({
      source: "engine",
      text: "Stockfish",
    });
  });

  it("say Override for an Override, even one equal to the default", () => {
    const same: SettingLayer = {
      source: "override",
      label: "Override",
      value: "20+0.2",
      applied: true,
    };
    const layers = [instance, engine, same];
    expect(sourceTag(layers, true)).toEqual({ source: "override", text: "Override" });
    expect(defaultLayer(layers)?.value).toBe("20+0.2");
  });

  it("show the whole stack on hover, lowest first", () => {
    const skipped: SettingLayer = { source: "preset", label: "LTC", value: null, applied: false };
    expect(stackTitle("games", [{ ...instance, value: 20000 }, skipped])).toBe(
      "Instance: 20000\nLTC: no maximum (doesn't apply)",
    );
  });
});

describe("the settings list", () => {
  it("lists an Override under Changed from defaults, even one equal to the default", () => {
    const { changed, defaults } = splitRows("fixed_games", { tc: "10+0.1" }, null);
    expect(changed.map((row) => row.path)).toEqual(["tc"]);
    expect(defaults.map((row) => row.path)).not.toContain("tc");
  });

  it("keeps a setting where it was until its edit finishes", () => {
    const editing: Editing = { path: "tc", wasChanged: false };
    expect(splitRows("fixed_games", { tc: "1+0.01" }, editing).changed).toEqual([]);
  });

  it("moves a reset setting back to the defaults", () => {
    const overrides = withOverride(withOverride({}, "tc", "1+0.01"), "dev.threads", 2);
    const reset = withoutOverride(overrides, "tc");
    expect(splitRows("sprt", reset, null).changed.map((row) => row.path)).toEqual(["dev.threads"]);
  });

  it("hides another type's settings, keeping their edits for when it comes back", () => {
    const overrides = { elo1: 3, tc: "1+0.01" };
    expect(splitRows("fixed_games", overrides, null).changed.map((r) => r.path)).toEqual(["tc"]);
    expect(applicableOverrides(overrides, "fixed_games")).toEqual({ tc: "1+0.01" });
    expect(applicableOverrides(overrides, "sprt")).toEqual(overrides);
  });

  it("drops only that side's Build profile when a side's Engine changes", () => {
    const overrides = { "dev.profile": "tune", "base.profile": "tune", "dev.threads": 2 };
    const picked = { ...BLANK_SIDES, base: { engine: "other", ref: "v1", bench: "" } };
    expect(withEngine(picked, overrides, "dev", "stub")).toEqual({
      sides: { ...picked, dev: { engine: "stub", ref: "", bench: "" } },
      overrides: { "base.profile": "tune", "dev.threads": 2 },
    });
  });

  it("changes Base with Dev while Base follows Dev's Engine", () => {
    const typed = {
      dev: { engine: null, ref: "patch", bench: "" },
      base: { engine: null, ref: "v1", bench: "" },
    };
    const { sides, overrides } = withEngine(typed, { "base.profile": "tune" }, "dev", "stub");
    // Dev keeps its Revision; Base's belonged to the old Engine.
    expect(sides).toEqual({
      dev: { engine: "stub", ref: "patch", bench: "" },
      base: { engine: null, ref: "", bench: "" },
    });
    expect(overrides).toEqual({});
  });
});

describe("a draft's sides", () => {
  it("leave a blank Revision and Bench to the server", () => {
    expect(draftSide({ engine: null, ref: " ", bench: "" }, "stub")).toEqual({
      engine: "stub",
      ref: null,
      bench: null,
    });
    expect(draftSide({ engine: null, ref: "patch ", bench: "1234" }, "stub")).toEqual({
      engine: "stub",
      ref: "patch",
      bench: 1234,
    });
  });
});

describe("the draft's Overrides", () => {
  it("send only the settings of the test's type", () => {
    expect(draftOverrides({ elo1: 3, tc: "1+0.01", "base.threads": 4 }, "fixed_games")).toEqual({
      tc: "1+0.01",
      base: { threads: 4 },
    });
  });

  it("tell an inherited maximum from an explicit no maximum", () => {
    expect(draftOverrides({}, "sprt")).toEqual({});
    expect(draftOverrides({ games: null }, "sprt")).toEqual({ games: null });
    expect(formatValue("games", null)).toBe("no maximum");
  });

  it("offer no maximum only for an SPRT", () => {
    const games = SETTING_ROWS.find((row) => row.path === "games");
    expect(games && editorOf(games, "sprt")).toEqual({ kind: "nullable", none: "no maximum" });
    expect(games && editorOf(games, "fixed_games")).toEqual({ kind: "number" });
  });

  it("keep an SPRT's no maximum from a Fixed-games draft, for when SPRT comes back", () => {
    expect(draftOverrides({ games: null }, "fixed_games")).toEqual({});
    expect(splitRows("fixed_games", { games: null }, null).changed).toEqual([]);
    expect(draftOverrides({ games: null }, "sprt")).toEqual({ games: null });
  });

  it("read a blank edit as no change, never as none", () => {
    expect(parseEdit({ kind: "nullable", none: "no maximum" }, "")).toBeUndefined();
    expect(parseEdit({ kind: "nullable", none: "no maximum" }, "2000")).toBe(2000);
    expect(parseEdit({ kind: "number" }, " ")).toBeUndefined();
    // Limits are the server's to check.
    expect(parseEdit({ kind: "number" }, "-5")).toBe(-5);
  });
});

describe("field errors", () => {
  const problem = new ApiProblem({
    type: "validation-error",
    title: "Unprocessable Content",
    status: 422,
    errors: [
      {
        loc: ["settings", "dev", "threads"],
        msg: "Override: Input should be greater than or equal to 1",
        type: "x",
      },
      {
        loc: ["settings", "elo1"],
        msg: "Elo1 must be at least 0.01 greater than Elo0.",
        type: "value_error",
      },
      { loc: ["body", "overrides", "tc"], msg: "String should match pattern", type: "x" },
      { loc: ["body", "dev", "ref"], msg: "Field required", type: "missing" },
      {
        loc: ["body", "preset"],
        msg: "Stockfish, on Dev, has no Preset called LTC.",
        type: "value_error",
      },
      { loc: ["query"], msg: "Something else", type: "x" },
    ],
  });

  it("go beside the setting or field each names", () => {
    expect(fieldErrors(problem)).toEqual({
      fields: {
        "dev.threads": ["Override: Input should be greater than or equal to 1."],
        elo1: ["Elo1 must be at least 0.01 greater than Elo0."],
        tc: ["String should match pattern."],
        "dev.ref": ["Field required."],
        preset: ["Stockfish, on Dev, has no Preset called LTC."],
      },
      rest: ["Something else."],
    });
  });

  it("put a problem that names no field apart", () => {
    const missing = new ApiProblem({
      type: "revision-not-found",
      title: "Unprocessable Content",
      status: 422,
      detail: "No branch, tag or commit is called nope.",
    });
    expect(fieldErrors(missing)).toEqual({
      fields: {},
      rest: ["No branch, tag or commit is called nope."],
    });
    expect(fieldErrors(null)).toEqual({ fields: {}, rest: [] });
  });
});
