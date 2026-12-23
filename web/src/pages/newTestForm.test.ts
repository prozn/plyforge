import { describe, expect, it } from "vitest";
import { ApiProblem, problemOf } from "@/api/fetcher";
import type {
  SettingLayer,
  SettingPath,
  SidedSettings,
  SideSettings,
  SpsaParameter,
  Test,
  TestPreview,
} from "@/api/generated/model";
import {
  BLANK_SIDES,
  defaultLayer,
  draftOverrides,
  draftSide,
  type Editing,
  editorOf,
  effectiveValue,
  type FormSettingPath,
  fieldErrors,
  fileNames,
  formatAuditSettingValue,
  formatParameters,
  formatValue,
  formPath,
  formPreview,
  labelOf,
  matchesShownPath,
  overridesOf,
  parseEdit,
  parseParameters,
  parseSettingValue,
  presetNotes,
  referenceNpsNote,
  refusedPreview,
  reportRows,
  rowsOf,
  SETTING_ROWS,
  settingErrors,
  sourceTag,
  splitRows,
  stackTitle,
  TEST_SETTING_AUDIT_LABELS,
  testDraft,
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
      if (row.editor.kind === "structured") {
        const numbers = Object.fromEntries(
          row.editor.fields.map((f) => [f.key, Number(f.placeholder)]),
        );
        return row.editor.build(numbers, false);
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
        (key === "dev" || key === "base") && typeof value === "object" && value !== null
          ? Object.keys(value).map((name) => `${key}.${name}`)
          : [formPath(key, type)],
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

  it("send resign and draw adjudication rules or explicit off, and format them", () => {
    const resign = { move_count: 3, score: 600, two_sided: true };
    const draw = { move_number: 34, move_count: 8, score: 20 };
    expect(draftOverrides(withOverride({}, "resign", "sprt", resign), "sprt")).toEqual({ resign });
    expect(draftOverrides(withOverride({}, "resign", "sprt", null), "sprt")).toEqual({
      resign: null,
    });
    expect(draftOverrides(withOverride({}, "draw", "spsa", draw), "spsa")).toEqual({ draw });
    expect(draftOverrides(withOverride({}, "draw", "spsa", null), "spsa")).toEqual({ draw: null });
    expect(formatValue("resign", null)).toBe("Off");
    expect(formatValue("resign", { move_count: 1, score: 500, two_sided: false })).toBe(
      "1 move, 500 cp",
    );
    expect(formatValue("resign", resign)).toBe("3 moves, 600 cp, two-sided");
    expect(formatValue("draw", null)).toBe("Off");
    expect(formatValue("draw", draw)).toBe("move 34, 8 moves, 20 cp");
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

describe("A preview refused for its settings", () => {
  const refusal = (body: object) =>
    problemOf(
      Response.json(
        {
          type: "validation-error",
          title: "Unprocessable Content",
          status: 422,
          errors: [
            {
              loc: ["settings", "parameters"],
              msg: "No default gives the Parameters.",
              type: "missing",
            },
          ],
          ...body,
        },
        { status: 422, headers: { "Content-Type": "application/problem+json" } },
      ),
    );
  const partial = {
    settings: { tc: "10+0.1", iterations: 10000, spsa_alpha: 0.602, parameters: null },
    sources: { tc: "instance", iterations: "instance" },
    stack: {
      iterations: [{ source: "instance", label: "Instance", value: 10000, applied: true }],
    },
    notices: [],
  };

  it("carries the settings that resolved", async () => {
    const problem = await refusal({ preview: partial });
    expect(refusedPreview(problem)).toEqual({ problem, preview: partial });
  });

  it("carries none when the server sent none, or something else", async () => {
    expect(refusedPreview(await refusal({}))).toBeUndefined();
    expect(refusedPreview(await refusal({ preview: { settings: {} } }))).toBeUndefined();
    expect(refusedPreview(new Error("offline"))).toBeUndefined();
    expect(refusedPreview(null)).toBeUndefined();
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
    expect(draftOverrides(edits, "sprt")).toEqual({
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

  it("list an SPSA test's schedule and parameters in place of games and hypotheses", () => {
    const paths = rowsOf("spsa").map((row) => row.path);
    expect(paths).toEqual(
      expect.arrayContaining([
        "tc",
        "iterations",
        "spsa_alpha",
        "spsa_gamma",
        "a_ratio",
        "pairs_per_perturbation",
        "parameters",
        "dev.threads",
      ]),
    );
    expect(paths).not.toContain("games");
    expect(paths).not.toContain("elo0");
    expect(rowsOf("sprt").map((row) => row.path)).not.toContain("parameters");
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

  it("send the parameters, the schedule and automatic Perturbations as Overrides", () => {
    let edits = withOverride({}, "parameters", "spsa", [futility]);
    edits = withOverride(edits, "iterations", "spsa", 500);
    edits = withOverride(edits, "pairs_per_perturbation", "spsa", null);
    expect(draftOverrides(edits, "spsa")).toEqual({
      parameters: [futility],
      iterations: 500,
      pairs_per_perturbation: null,
    });
    expect(draftOverrides(edits, "sprt")).toEqual({});
  });

  it("show parameters by name, and automatic Perturbations with their size", () => {
    expect(formatValue("parameters", [futility, depth])).toBe("Futility, Depth");
    expect(formatValue("pairs_per_perturbation", null)).toBe("automatic (8 pairs)");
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

it("drops only the changed Engine's extra-options Override", () => {
  const edits = withOverride(
    withOverride({}, "dev.options", "sprt", ""),
    "base.options",
    "sprt",
    "ABC=1",
  );
  const changed = withEngine(BLANK_SIDES, edits, "base", "other");
  expect(draftOverrides(changed.edits, "sprt")).toEqual({ dev: { options: "" } });
});

describe("an SPSA test's one configuration", () => {
  const sides = {
    dev: { engine: null, ref: "patch", bench: "1234" },
    base: { engine: "other", ref: "main", bench: "" },
  };
  const edits = { "dev.threads": 2, "base.threads": 4, "dev.options": "Contempt=10", tc: "60+0.6" };

  it("lists one of each per-side setting, named without a side", () => {
    const sideRows = rowsOf("spsa").filter((row) => row.group === "Per side");
    expect(sideRows.map((row) => row.path)).toEqual([
      "dev.profile",
      "dev.network",
      "dev.threads",
      "dev.hash",
      "dev.options",
    ]);
    expect(sideRows.map((row) => labelOf(row, "spsa"))).toEqual([
      "Build profile",
      "Network",
      "Threads",
      "Hash",
      "Extra UCI options",
    ]);
    expect(rowsOf("sprt").some((row) => row.path === "base.threads")).toBe(true);
  });

  it("goes as tuned, its Overrides without a side", () => {
    const draft = testDraft({
      type: "spsa",
      sides,
      dev: "stub",
      base: "other",
      preset: null,
      edits,
    });
    expect(draft).toEqual({
      type: "spsa",
      tuned: { engine: "stub", ref: "patch", bench: 1234 },
      preset: null,
      overrides: { tc: "60+0.6", threads: 2, options: "Contempt=10" },
    });
  });

  it("leaves other types with Dev and Base, each with its own Overrides", () => {
    const draft = testDraft({
      type: "sprt",
      sides,
      dev: "stub",
      base: "other",
      preset: "LTC",
      edits,
      cloneOf: 7,
    });
    expect(draft).toEqual({
      type: "sprt",
      dev: { engine: "stub", ref: "patch", bench: 1234 },
      base: { engine: "other", ref: "main", bench: null },
      preset: "LTC",
      overrides: {
        tc: "60+0.6",
        dev: { threads: 2, options: "Contempt=10" },
        base: { threads: 4 },
      },
      clone_of: 7,
    });
  });

  it("shows the preview's settings of its one configuration as Dev's", () => {
    const layers: SettingLayer[] = [
      { source: "instance", label: "Instance", value: 1, applied: true },
    ];
    const preview: Pick<TestPreview, "sources" | "stack"> = {
      sources: { tc: "instance", threads: "instance" },
      stack: { tc: layers, threads: layers },
    };
    const shown = formPreview(preview, "spsa");
    expect(shown.sources).toEqual({ tc: "instance", "dev.threads": "instance" });
    expect(Object.keys(shown.stack)).toEqual(["tc", "dev.threads"]);
  });

  it("puts problems with it beside Dev's fields", () => {
    const problem = new ApiProblem({
      type: "validation-error",
      title: "Unprocessable Content",
      status: 422,
      errors: [
        { loc: ["settings", "threads"], msg: "Too many", type: "x" },
        { loc: ["body", "overrides", "hash"], msg: "Too big", type: "x" },
        { loc: ["body", "tuned", "ref"], msg: "Field required", type: "missing" },
        { loc: ["settings", "tc"], msg: "Bad clock", type: "x" },
      ],
    });
    expect(fieldErrors(problem, "spsa").fields).toEqual({
      "dev.threads": ["Too many."],
      "dev.hash": ["Too big."],
      "dev.ref": ["Field required."],
      tc: ["Bad clock."],
    });
  });

  it("attaches structured sub-field errors to adjudication and SPSA parameter rows", () => {
    const problem = new ApiProblem({
      type: "validation-error",
      title: "Unprocessable Content",
      status: 422,
      errors: [
        { loc: ["body", "overrides", "resign", "move_count"], msg: "Must be >= 1", type: "x" },
        { loc: ["body", "overrides", "draw", "score"], msg: "Must be >= 0", type: "x" },
        { loc: ["settings", "parameters", 0], msg: "Underivable schedule", type: "x" },
        { loc: ["body", "overrides", "parameters", 1, "name"], msg: "Reserved option", type: "x" },
      ],
    });
    const { fields } = fieldErrors(problem, "spsa");
    expect(settingErrors(fields, "resign")).toEqual({
      row: [],
      subfields: { move_count: ["Must be >= 1."] },
      all: ["Move count: Must be >= 1."],
    });
    expect(settingErrors(fields, "draw")).toEqual({
      row: [],
      subfields: { score: ["Must be >= 0."] },
      all: ["Score: Must be >= 0."],
    });
    expect(settingErrors(fields, "parameters")).toEqual({
      row: [],
      subfields: {
        "0": ["Underivable schedule."],
        "1.name": ["Reserved option."],
      },
      all: ["Line 1: Underivable schedule.", "Line 2 (name): Reserved option."],
    });
    const shown = new Set(["resign", "draw", "parameters"]);
    expect(matchesShownPath("resign.move_count", shown)).toBe(true);
    expect(matchesShownPath("parameters.1.name", shown)).toBe(true);
    expect(matchesShownPath("other.field", shown)).toBe(false);
  });
});

describe("setting descriptor registry", () => {
  it("registers every test-wide SidedSettings key with an audit label", () => {
    type TestWideKey = Exclude<keyof SidedSettings, "dev" | "base">;
    type Missing = Exclude<TestWideKey, FormSettingPath>;
    const noMissing: Missing extends never ? true : never = true;
    expect(noMissing).toBe(true);
    for (const row of SETTING_ROWS) {
      expect(TEST_SETTING_AUDIT_LABELS[row.path]).toBeTruthy();
    }
  });

  it("has a row for every path the server keys a setting by", () => {
    // The server also keys an SPSA test's one configuration without a side, and Base's
    // Revision, which the form edits apart from the settings.
    type Missing = Exclude<SettingPath, FormSettingPath | keyof SideSettings | "base.ref">;
    const noMissing: Missing extends never ? true : never = true;
    expect(noMissing).toBe(true);
  });

  it("parses valid values and rejects mismatched shapes via parseSettingValue", () => {
    expect(parseSettingValue("tc", "10+0.1")).toBe("10+0.1");
    expect(parseSettingValue("tc", 42)).toBeUndefined();
    expect(parseSettingValue("games", null)).toBeNull();
    expect(parseSettingValue("games", 2000)).toBe(2000);
    expect(parseSettingValue("games", "2000")).toBeUndefined();
    expect(parseSettingValue("elo_model", "normalized")).toBe("normalized");
    expect(parseSettingValue("elo_model", "bogus")).toBeUndefined();
    expect(parseSettingValue("resign", null)).toBeNull();
    expect(parseSettingValue("resign", { move_count: 3, score: 600 })).toEqual({
      move_count: 3,
      score: 600,
      two_sided: false,
    });
    expect(parseSettingValue("resign", { move_count: "3", score: 600 })).toBeUndefined();
    expect(parseSettingValue("dev.threads", 4)).toBe(4);
    expect(parseSettingValue("dev.threads", null)).toBeUndefined();
    expect(parseSettingValue("dev.network", null)).toBeNull();
  });

  it("formats audit values for Books, Networks, and adjudication rules", () => {
    const sha = "ab".repeat(32);
    expect(formatAuditSettingValue("book", sha)).toBe("abababababab");
    expect(formatAuditSettingValue("network", sha)).toBe("abababababab");
    expect(formatAuditSettingValue("dev.network", sha)).toBe("abababababab");
    expect(formatAuditSettingValue("book", null)).toBeUndefined();
    expect(formatAuditSettingValue("resign", { move_count: 3, score: 600, two_sided: true })).toBe(
      "3 moves, 600 cp, two-sided",
    );
    expect(formatAuditSettingValue("resign", null)).toBeUndefined();
    expect(formatAuditSettingValue("draw", { move_number: 34, move_count: 8, score: 20 })).toBe(
      "move 34, 8 moves, 20 cp",
    );
  });

  it("drives TestReport Configuration rows by section and test type", () => {
    const baseTest: Test = {
      actions: [],
      author: "ada",
      base: { ref: "main", sha: "b".repeat(40), bench: 100, bench_typed: false },
      base_engine: "stub",
      base_hash: null,
      base_network: null,
      base_options: "",
      base_profile: "default",
      base_threads: 1,
      book: {
        sha256: "a".repeat(64),
        name: "UHO",
        format: "epd",
        variant: "standard",
        plies: null,
      },
      build_failing: false,
      created_at: "2026-01-01T00:00:00Z",
      description: "",
      dev: { ref: "patch", sha: "c".repeat(40), bench: 100, bench_typed: false },
      dev_hash: 16,
      dev_network: { sha256: "d".repeat(64), name: "nn-1" },
      dev_options: "Contempt=5",
      dev_profile: "default",
      dev_threads: 2,
      draw: { move_number: 34, move_count: 8, score: 20 },
      endings: {
        adjudication: 0,
        disconnect: 0,
        illegal_move: 0,
        interrupted: 0,
        normal: 0,
        stall: 0,
        time_forfeit: 0,
      },
      engine: "stub",
      eta_seconds: null,
      finished_at: null,
      games: 20000,
      id: 1,
      llr_trend: null,
      elo_trend: null,
      overrides: {},
      pgns: { games: 0, bytes: 0, deleted: false },
      preset: null,
      priority: 5,
      reference_nps: 1_000_000,
      resign: { move_count: 3, score: 600, two_sided: true },
      results: {
        games: 0,
        wins: 0,
        losses: 0,
        draws: 0,
        pentanomial: [0, 0, 0, 0, 0],
      },
      save_pgns: true,
      scale_method: "base",
      sources: {},
      sprt: {
        elo0: 0,
        elo1: 2,
        model: "normalized",
        alpha: 0.05,
        beta: 0.05,
        lower: -2.94,
        upper: 2.94,
      },
      spsa: null,
      spsa_progress: null,
      state: "pending",
      stats: null,
      syzygy: 5,
      tc: "10+0.1",
      throughput: 100,
      title: "",
      type: "sprt",
      verdict: null,
      workers: 0,
    };

    expect(reportRows(baseTest, "time")).toEqual([
      { term: "Time control", value: "10+0.1", paths: ["tc"] },
    ]);
    expect(reportRows(baseTest, "scaling")).toEqual([
      { term: "Scaled by", value: "Base", paths: ["scale_method"] },
    ]);
    expect(reportRows(baseTest, "rules")).toEqual([
      { term: "Maximum games", value: "20,000", paths: ["games"] },
      { term: "Syzygy", value: "5-piece", paths: ["syzygy"] },
      { term: "Resign", value: "3 moves, 600 cp, two-sided", testId: "resign", paths: ["resign"] },
      { term: "Draw", value: "move 34, 8 moves, 20 cp", testId: "draw", paths: ["draw"] },
      { term: "Book", value: "UHO (EPD)", testId: "book", paths: ["book"] },
      { term: "Save PGNs", value: "On", paths: ["save_pgns"] },
    ]);
    expect(reportRows(baseTest, "scheduling")).toEqual([
      { term: "Priority", value: "5", testId: "priority", paths: ["priority"] },
      { term: "Throughput", value: "100", testId: "throughput", paths: ["throughput"] },
    ]);
    expect(reportRows(baseTest, "sides").map((r) => [r.paths[0], r.value])).toEqual([
      ["dev.profile", "default"],
      ["dev.network", "nn-1 (dddddddddddd)"],
      ["dev.threads", "2"],
      ["dev.hash", "16"],
      ["dev.options", "Contempt=5"],
      ["base.profile", "default"],
      ["base.threads", "1"],
      ["base.options", "None"],
    ]);

    const spsaRules = reportRows(
      { ...baseTest, type: "spsa", sprt: null, games: null, syzygy: null },
      "rules",
    );
    expect(spsaRules.flatMap((r) => r.paths)).not.toContain("games");
    expect(spsaRules.find((r) => r.paths[0] === "syzygy")?.value).toBe("None");
  });
});
