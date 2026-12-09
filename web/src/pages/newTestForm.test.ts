import { describe, expect, it } from "vitest";
import { ApiProblem } from "@/api/fetcher";
import type { SettingLayer, SpsaParameter } from "@/api/generated/model";
import {
  BLANK_SIDES,
  defaultLayer,
  draftOverrides,
  draftSide,
  type Editing,
  editorOf,
  effectiveValue,
  fieldErrors,
  fileNames,
  formatParameters,
  formatValue,
  overridesOf,
  parseEdit,
  parseParameters,
  presetNotes,
  referenceNpsNote,
  rowsOf,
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

describe("a setting's effective value", () => {
  it("is the Override, or else the defaults' value", () => {
    expect(effectiveValue([instance, engine], "tc", {})).toBe("20+0.2");
    expect(effectiveValue([instance, engine], "tc", { tc: "1+0.01" })).toBe("1+0.01");
  });

  it("is none where the preview applies no layer, as for a side that builds without a Network", () => {
    const unused: SettingLayer[] = [
      { source: "engine", label: "Stub", value: "a".repeat(64), applied: false },
      { source: "override", label: "Override", value: "b".repeat(64), applied: false },
    ];
    expect(effectiveValue(unused, "dev.network", { "dev.network": "b".repeat(64) })).toBeNull();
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
    const edits = withOverride(withOverride({}, "tc", "sprt", "1+0.01"), "dev.threads", "sprt", 2);
    const reset = withoutOverride(edits, "tc", "sprt");
    expect(splitRows("sprt", reset, null).changed.map((row) => row.path)).toEqual(["dev.threads"]);
  });

  it("hides another type's settings, keeping their edits for when it comes back", () => {
    const edits = { elo1: 3, tc: "1+0.01" };
    expect(splitRows("fixed_games", edits, null).changed.map((r) => r.path)).toEqual(["tc"]);
    expect(overridesOf(edits, "fixed_games")).toEqual({ tc: "1+0.01" });
    expect(overridesOf(edits, "sprt")).toEqual(edits);
  });

  it("drops only that side's Build profile and Network when a side's Engine changes", () => {
    const overrides = {
      "dev.profile": "tune",
      "dev.network": "a".repeat(64),
      "base.profile": "tune",
      "base.network": null,
      "dev.threads": 2,
    };
    const picked = { ...BLANK_SIDES, base: { engine: "other", ref: "v1", bench: "" } };
    expect(withEngine(picked, overrides, "dev", "stub")).toEqual({
      sides: { ...picked, dev: { engine: "stub", ref: "", bench: "" } },
      edits: { "base.profile": "tune", "base.network": null, "dev.threads": 2 },
    });
  });

  it("changes Base with Dev while Base follows Dev's Engine", () => {
    const typed = {
      dev: { engine: null, ref: "patch", bench: "" },
      base: { engine: null, ref: "v1", bench: "" },
    };
    const { sides, edits } = withEngine(typed, { "base.profile": "tune" }, "dev", "stub");
    // Dev keeps its Revision; Base's belonged to the old Engine.
    expect(sides).toEqual({
      dev: { engine: "stub", ref: "patch", bench: "" },
      base: { engine: null, ref: "", bench: "" },
    });
    expect(edits).toEqual({});
  });

  it("drops Base's Revision and Bench with its Engine", () => {
    const typed = { ...BLANK_SIDES, base: { engine: null, ref: "v1", bench: "1234" } };
    expect(withEngine(typed, {}, "base", "other").sides.base).toEqual({
      engine: "other",
      ref: "",
      bench: "",
    });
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
    const noMaximum = withOverride({}, "games", "sprt", null);
    expect(draftOverrides(noMaximum, "sprt")).toEqual({ games: null });
    expect(formatValue("games", null)).toBe("no maximum");
  });

  it("offer no maximum only for an SPRT", () => {
    const games = SETTING_ROWS.find((row) => row.path === "games");
    expect(games && editorOf(games, "sprt")).toEqual({ kind: "nullable", none: "no maximum" });
    expect(games && editorOf(games, "fixed_games")).toEqual({ kind: "number" });
  });

  it("keep an SPRT's maximum apart from a Fixed-games test's games", () => {
    const noMaximum = withOverride({}, "games", "sprt", null);
    expect(draftOverrides(noMaximum, "fixed_games")).toEqual({});
    expect(splitRows("fixed_games", noMaximum, null).changed).toEqual([]);
    // Editing Fixed-games' games leaves SPRT's no maximum for when SPRT comes back.
    const both = withOverride(noMaximum, "games", "fixed_games", 2000);
    expect(draftOverrides(both, "fixed_games")).toEqual({ games: 2000 });
    expect(draftOverrides(both, "sprt")).toEqual({ games: null });
  });

  it("send an Override of every setting the form shows", () => {
    const sample = (row: (typeof SETTING_ROWS)[number]) => {
      if (row.editor.kind === "choice") return row.editor.choices[0]?.value ?? "";
      if (row.editor.kind === "book" || row.editor.kind === "network") return "a".repeat(64);
      if (row.editor.kind === "switch") return true;
      if (row.editor.kind === "parameters") {
        return [{ name: "P", kind: "int", start: 1, min: 0, max: 2, c_end: 1, r_end: 1 }];
      }
      return row.editor.kind === "text" || row.editor.kind === "profile" ? "x" : 2;
    };
    const edits = withOverride(
      Object.fromEntries(SETTING_ROWS.map((row) => [row.path, sample(row)])),
      "games",
      "sprt",
      2,
    );
    const paths = (["sprt", "spsa"] as const).flatMap((type) =>
      Object.entries(draftOverrides(edits, type)).flatMap(([key, value]) =>
        typeof value === "object" && value !== null && !Array.isArray(value)
          ? Object.keys(value).map((name) => `${key}.${name}`)
          : [key],
      ),
    );
    expect([...new Set(paths)].sort()).toEqual(SETTING_ROWS.map((row) => row.path).sort());
  });

  it("send Save PGNs as on or off, and show it so", () => {
    expect(draftOverrides(withOverride({}, "save_pgns", "spsa", true), "sprt")).toEqual({
      save_pgns: true,
    });
    expect(draftOverrides(withOverride({}, "save_pgns", "sprt", false), "sprt")).toEqual({
      save_pgns: false,
    });
    expect([formatValue("save_pgns", true), formatValue("save_pgns", false)]).toEqual([
      "On",
      "Off",
    ]);
  });

  it("send a Book by hash, and no Book as an explicit none", () => {
    const sha = "a".repeat(64);
    expect(draftOverrides(withOverride({}, "book", "sprt", sha), "fixed_games")).toEqual({
      book: sha,
    });
    expect(draftOverrides(withOverride({}, "book", "sprt", null), "sprt")).toEqual({
      book: null,
    });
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
      {
        loc: ["body", "overrides", "tc"],
        msg: "the depth must be at most 255",
        type: "value_error",
      },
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
        tc: ["the depth must be at most 255."],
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

describe("Books", () => {
  const live = "a".repeat(64);
  const deleted = "b".repeat(64);
  const missing = "d".repeat(64);
  const books = fileNames([
    { sha256: live, name: "UHO 2024", state: "live" },
    { sha256: deleted, name: "Old openings", state: "deleted" },
    { sha256: missing, name: "Lost openings", state: "missing" },
  ]);

  it("show a Book by name, marking one deleted or whose file is missing", () => {
    expect(formatValue("book", live, books)).toBe("UHO 2024");
    expect(formatValue("book", deleted, books)).toBe("Old openings (Deleted)");
    expect(formatValue("book", missing, books)).toBe("Lost openings (File missing)");
    expect(formatValue("book", null, books)).toBe("No Book");
  });

  it("show a Book the list lacks by its short hash", () => {
    expect(formatValue("book", "c".repeat(64), books)).toBe("cccccccccccc");
  });

  it("name Books in the stack's hover too", () => {
    const layer: SettingLayer = {
      source: "instance",
      label: "Instance",
      value: deleted,
      applied: true,
    };
    expect(stackTitle("book", [layer], books)).toBe("Instance: Old openings (Deleted)");
  });
});

describe("Networks", () => {
  const live = "a".repeat(64);
  const deleted = "b".repeat(64);
  const networks = fileNames([
    { sha256: live, name: "nn-1", state: "live" },
    { sha256: deleted, name: "nn-0", state: "deleted" },
  ]);

  it("send each side's Network by hash, and no Network as an explicit none", () => {
    const edits = withOverride(
      withOverride({}, "dev.network", "sprt", live),
      "base.network",
      "sprt",
      null,
    );
    expect(draftOverrides(edits, "fixed_games")).toEqual({
      dev: { network: live },
      base: { network: null },
    });
  });

  it("show a side's Network by name from its Engine's, marking one deleted", () => {
    expect(formatValue("dev.network", live, undefined, networks)).toBe("nn-1");
    expect(formatValue("base.network", deleted, undefined, networks)).toBe("nn-0 (Deleted)");
    expect(formatValue("dev.network", null, undefined, networks)).toBe("No Network");
    expect(formatValue("dev.network", "c".repeat(64))).toBe("cccccccccccc");
  });
});

describe("saving Overrides as a Preset", () => {
  const sha = "a".repeat(64);

  it("says Dev's value is kept where the sides differ", () => {
    expect(presetNotes({ "dev.threads": 2, "base.threads": 4 }, new Set())).toEqual([
      "A Preset holds one value of each per-side setting, for both sides. Dev and Base differ here, so Dev's is saved.",
    ]);
  });

  it("says a Network only Base overrode, which Dev's Engine lacks, isn't saved", () => {
    expect(presetNotes({ "base.network": sha }, new Set())).toEqual([
      "Base's Network isn't one of Dev's Engine's, so the Preset leaves it out.",
    ]);
    expect(presetNotes({ "base.network": sha }, new Set([sha]))).toEqual([]);
    expect(presetNotes({ "base.network": null }, new Set())).toEqual([]);
    expect(presetNotes({ "dev.network": sha, "base.network": sha }, new Set())).toEqual([]);
  });
});

describe("SPSA settings", () => {
  const futility: SpsaParameter = {
    name: "Futility",
    kind: "float",
    start: 50,
    min: 0,
    max: 100,
    c_end: 2,
    r_end: 0.25,
  };
  const depth: SpsaParameter = {
    name: "Depth",
    kind: "int",
    start: 6,
    min: 1,
    max: 12,
    c_end: 1,
    r_end: 0.5,
  };

  it("list an SPSA test's schedule, parameters, and single-configuration engine rows", () => {
    const spsaRows = rowsOf("spsa");
    const paths = spsaRows.map((row) => row.path);
    expect(paths).toEqual(
      expect.arrayContaining([
        "tc",
        "iterations",
        "spsa_alpha",
        "spsa_gamma",
        "a_ratio",
        "pairs_per_perturbation",
        "parameters",
        "profile",
        "network",
        "threads",
        "hash",
        "options",
      ]),
    );
    expect(spsaRows.filter((row) => row.group === "Engine").map((row) => row.path)).toEqual([
      "profile",
      "network",
      "threads",
      "hash",
      "options",
    ]);
    expect(paths).not.toContain("games");
    expect(paths).not.toContain("elo0");
    expect(paths.some((p) => p.startsWith("dev.") || p.startsWith("base."))).toBe(false);
    const sprtPaths = rowsOf("sprt").map((row) => row.path);
    expect(sprtPaths).not.toContain("parameters");
    expect(sprtPaths).toEqual(expect.arrayContaining(["dev.threads", "base.threads"]));
    expect(sprtPaths).not.toContain("threads");
  });

  it("read parameters one per line: name, kind, start, min, max, c_end and r_end", () => {
    const text = "Futility, float, 50, 0, 100, 2, 0.25\n\n  Depth,int,6,1,12,1,0.5  \n";
    expect(parseParameters(text)).toEqual({ parameters: [futility, depth] });
    expect(formatParameters([futility, depth])).toBe(
      "Futility, float, 50, 0, 100, 2, 0.25\nDepth, int, 6, 1, 12, 1, 0.5",
    );
  });

  it("say which line of parameters it can't read", () => {
    expect(parseParameters("Futility, float, 50, 0, 100, 2")).toEqual({
      error: "Line 1: give name, int or float, start, min, max, c_end and r_end.",
    });
    expect(
      parseParameters("Futility, float, 50, 0, 100, 2, 0.25\nDepth, long, 6, 1, 12, 1, 1"),
    ).toEqual({
      error: "Line 2: the kind is int or float, not long.",
    });
    expect(parseParameters("Depth, int, six, 1, 12, 1, 1")).toEqual({
      error: "Line 1: start is not a number.",
    });
  });

  it("send shared engine settings and SPSA schedule as flat Overrides without dev or base", () => {
    const sha = "a".repeat(64);
    let edits = withOverride({}, "parameters", "spsa", [futility]);
    edits = withOverride(edits, "iterations", "spsa", 500);
    edits = withOverride(edits, "pairs_per_perturbation", "spsa", null);
    edits = withOverride(edits, "profile", "spsa", "tune");
    edits = withOverride(edits, "network", "spsa", sha);
    edits = withOverride(edits, "threads", "spsa", 4);
    edits = withOverride(edits, "hash", "spsa", 64);
    edits = withOverride(edits, "options", "spsa", "Contempt=5");
    edits = withOverride(edits, "dev.threads", "sprt", 8);
    expect(draftOverrides(edits, "spsa")).toEqual({
      parameters: [futility],
      iterations: 500,
      pairs_per_perturbation: null,
      profile: "tune",
      network: sha,
      threads: 4,
      hash: 64,
      options: "Contempt=5",
    });
    expect(draftOverrides(edits, "sprt")).toEqual({ dev: { threads: 8 } });
  });

  it("show parameters by name, and automatic Perturbations as automatic", () => {
    expect(formatValue("parameters", [futility, depth])).toBe("Futility, Depth");
    expect(formatValue("pairs_per_perturbation", null)).toBe("automatic");
  });

  it("maps single-configuration SPSA validation errors to their fields", () => {
    const problem = new ApiProblem({
      type: "validation-error",
      title: "Unprocessable Content",
      status: 422,
      errors: [
        { loc: ["body", "engine"], msg: "Field required", type: "missing" },
        { loc: ["body", "ref"], msg: "Field required", type: "missing" },
        { loc: ["body", "bench"], msg: "No bench line", type: "bench-missing" },
        { loc: ["body", "overrides", "options"], msg: "Bad option", type: "value_error" },
        { loc: ["settings", "options"], msg: "Clashes", type: "value_error" },
      ],
    });
    expect(fieldErrors(problem).fields).toEqual({
      engine: ["Field required."],
      ref: ["Field required."],
      bench: ["No bench line."],
      options: ["Bad option.", "Clashes."],
    });
  });
});

describe("a clone's changed Reference NPS", () => {
  it("scales a clock or movetime", () => {
    for (const tc of ["10+0.1", "MT=100"]) {
      expect(referenceNpsNote(tc, 2000000, 1000000, 7)).toBe(
        "Reference NPS is now 2,000,000, which scales the time control; #7 had 1,000,000.",
      );
    }
  });

  it("never scales nodes or depth", () => {
    for (const tc of ["N=25000", "D=12"]) {
      expect(referenceNpsNote(tc, 2000000, 1000000, 7)).toBe(
        "Reference NPS is now 2,000,000; #7 had 1,000,000. It doesn't scale a nodes or depth time control.",
      );
    }
  });
});

it("drops only the changed Engine's extra-options, profile, and network Overrides", () => {
  let edits = withOverride(
    withOverride({}, "dev.options", "sprt", ""),
    "base.options",
    "sprt",
    "ABC=1",
  );
  edits = withOverride(edits, "profile", "spsa", "tune");
  edits = withOverride(edits, "network", "spsa", "a".repeat(64));
  edits = withOverride(edits, "options", "spsa", "XYZ=2");
  edits = withOverride(edits, "threads", "spsa", 4);
  const baseChanged = withEngine(BLANK_SIDES, edits, "base", "other");
  expect(draftOverrides(baseChanged.edits, "sprt")).toEqual({ dev: { options: "" } });
  expect(draftOverrides(baseChanged.edits, "spsa")).toEqual({
    profile: "tune",
    network: "a".repeat(64),
    options: "XYZ=2",
    threads: 4,
  });
  const devChanged = withEngine(BLANK_SIDES, edits, "dev", "other");
  expect(draftOverrides(devChanged.edits, "spsa")).toEqual({ threads: 4 });
});
