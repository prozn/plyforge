import { describe, expect, it } from "vitest";
import type { Engine, SpsaParameter, TestClone } from "@/api/generated/model";
import {
  changedSince,
  cloneInputs,
  engineInherited,
  fromLayer,
  layerFieldOf,
  layerRows,
  overriddenPaths,
  settleClone,
  toLayer,
} from "./defaultsLayers";
import { draftOverrides, formatValue } from "./newTestForm";

describe("layer values", () => {
  it("read an Engine's defaults by path and write them back", () => {
    const defaults = { elo1: 3, dev: { threads: 2 }, base: { profile: "tune" } };
    const values = fromLayer("engine", defaults);
    expect(values).toEqual({ elo1: 3, "dev.threads": 2, "base.profile": "tune" });
    expect(toLayer("engine", values)).toEqual(defaults);
  });

  it("give the instance's threads to both sides as one setting", () => {
    const defaults = { tc: "10+0.1", games: null, save_pgns: false, threads: 1 };
    const values = fromLayer("instance", defaults);
    expect(values).toEqual({ tc: "10+0.1", games: null, save_pgns: false, "dev.threads": 1 });
    expect(toLayer("instance", values)).toEqual(defaults);
  });

  it("give a Preset one value per per-side setting", () => {
    const settings = { tc: "60+0.6", profile: "tune", threads: 8 };
    const values = fromLayer("preset", settings);
    expect(values).toEqual({ tc: "60+0.6", "dev.profile": "tune", "dev.threads": 8 });
    expect(toLayer("preset", values)).toEqual(settings);
  });

  it("leave out a cleared value, so the layer below passes through", () => {
    expect(toLayer("engine", { tc: "1+0.01" })).toEqual({ tc: "1+0.01" });
    expect(toLayer("engine", {})).toEqual({});
  });
});

describe("layer rows", () => {
  it("list the settings each layer holds", () => {
    const paths = (rows: { path: string }[]) => rows.map((row) => row.path);
    expect(paths(layerRows("instance", "fixed_games"))).toEqual([
      "tc",
      "games",
      "priority",
      "throughput",
      "scale_method",
      "syzygy",
      "resign",
      "draw",
      "book",
      "save_pgns",
      "dev.threads",
      "dev.hash",
    ]);
    expect(paths(layerRows("engine", "fixed_games"))).toContain("base.profile");
    expect(paths(layerRows("engine", "sprt"))).toContain("book");
    expect(paths(layerRows("preset", "sprt"))).toContain("book");
    expect(paths(layerRows("preset", "fixed_games"))).toContain("elo0");
    expect(paths(layerRows("preset", "fixed_games"))).not.toContain("base.threads");
  });

  it("let a Preset name one Network, but neither the instance nor an Engine's defaults", () => {
    const paths = (rows: { path: string }[]) => rows.map((row) => row.path);
    const network = layerRows("preset", "sprt").find((row) => row.path === "dev.network");
    expect(network?.label).toBe("Network");
    expect(paths(layerRows("preset", "sprt"))).not.toContain("base.network");
    expect(paths(layerRows("instance", "sprt"))).not.toContain("dev.network");
    expect(paths(layerRows("engine", "sprt")).filter((p) => p.endsWith(".network"))).toEqual([]);
    const sha = "a".repeat(64);
    expect(toLayer("preset", fromLayer("preset", { network: sha }))).toEqual({ network: sha });
    expect(toLayer("preset", fromLayer("preset", { network: null }))).toEqual({ network: null });
  });

  it("name a shared per-side setting without a side", () => {
    const threads = layerRows("instance", "sprt").find((row) => row.path === "dev.threads");
    expect(threads?.label).toBe("Threads");
    const games = layerRows("instance", "sprt").find((row) => row.path === "games");
    expect(games?.label).toBe("Maximum games");
  });
});

describe("validation messages on a layer", () => {
  it("land on the setting they name", () => {
    expect(layerFieldOf("instance", ["body", "threads"])).toBe("dev.threads");
    expect(layerFieldOf("engine", ["body", "base", "profile"])).toBe("base.profile");
    expect(layerFieldOf("preset", ["body", "settings", "profile"])).toBe("dev.profile");
    expect(layerFieldOf("preset", ["body", "settings", "tc"])).toBe("tc");
    expect(layerFieldOf("preset", ["body", "settings", "book"])).toBe("book");
    expect(layerFieldOf("instance", ["body", "resign", "move_count"])).toBe("resign.move_count");
    expect(layerFieldOf("preset", ["body", "settings", "draw", "score"])).toBe("draw.score");
    expect(layerFieldOf("preset", ["body", "name"])).toBe("name");
  });
});

describe("an Engine's inherited values", () => {
  const instance = { tc: "10+0.1", threads: 1 };

  it("come from the instance, its threads for both sides", () => {
    expect(engineInherited("tc", instance, "default")).toEqual({
      source: "instance",
      label: "Instance",
      value: "10+0.1",
    });
    expect(engineInherited("base.threads", instance, "default")?.value).toBe(1);
  });

  it("are its default Build profile for each side", () => {
    expect(engineInherited("dev.profile", instance, "default")).toEqual({
      source: "engine",
      label: "Default Build profile",
      value: "default",
    });
  });
});

const clone: TestClone = {
  type: "sprt",
  dev: { engine: "stub", ref: "patch", bench: 1234 },
  base: { engine: "other", ref: null, bench: null },
  tuned: null,
  preset: "LTC",
  overrides: { games: null, elo0: 0, base: { threads: 1 } },
  title: "Faster movegen",
  description: "",
  original: { tc: "60+0.6", games: null, "base.threads": 1, "base.ref": "main" },
  changed: ["tc"],
};

describe("a clone", () => {
  it("opens as the form's inputs, its Overrides as edits of its type", () => {
    const inputs = cloneInputs(clone);
    expect(inputs.sides).toEqual({
      dev: { engine: "stub", ref: "patch", bench: "1234" },
      base: { engine: "other", ref: "", bench: "" },
    });
    expect(inputs.preset).toBe("LTC");
    expect(draftOverrides(inputs.edits, "sprt")).toEqual(clone.overrides);
    // An SPRT's maximum games isn't a Fixed-games test's games.
    expect(draftOverrides(inputs.edits, "fixed_games")).toEqual({ base: { threads: 1 } });
  });

  it("flags a value that differs from the original's", () => {
    expect(changedSince(clone.original, "tc", "120+1.2")).toEqual({ was: "60+0.6" });
    expect(changedSince(clone.original, "tc", "60+0.6")).toBeUndefined();
    expect(changedSince(clone.original, "games", null)).toBeUndefined();
    expect(changedSince(clone.original, "games", 20000)).toEqual({ was: null });
    expect(changedSince({ "dev.hash": null }, "dev.hash", 16)).toEqual({ was: null });
    expect(formatValue("dev.hash", null)).toBe("engine default");
    // A setting the original's type didn't have has nothing to differ from.
    expect(changedSince(clone.original, "elo1", 3)).toBeUndefined();
  });

  it("compares objects by value, whatever order their keys come in", () => {
    // The database may hand back a parameter's keys in another order than the layer's.
    const original = { parameters: [{ name: "Futility", kind: "float", start: 50 }] };
    const reordered = [{ start: 50, kind: "float", name: "Futility" }];
    expect(changedSince(original, "parameters", reordered)).toBeUndefined();
    const moved = [{ start: 60, kind: "float", name: "Futility" }];
    expect(changedSince(original, "parameters", moved)).toEqual({ was: original.parameters });
  });
});

function engine(slug: string, presets: string[] = []): Engine {
  return {
    slug,
    name: slug,
    archived_at: null,
    build_profiles: [],
    credential_set_at: null,
    default_base_ref: "main",
    forks: [],
    owners: [],
    presets: presets.map((name) => ({ name, settings: {} })),
    reference_nps: 1_000_000,
    datagen_command: null,
    datagen_extra_args: "",
    datagen_build_profile: null,
    repo_url: "",
    tests: { last_created_at: null, queued: 0, running: 0, total: 0 },
  };
}

describe("a clone settling on its Engines", () => {
  const inputs = cloneInputs({ ...clone, overrides: { dev: { profile: "tune" } } });
  const stub = { engine: engine("stub", ["LTC"]), same: true };
  const other = { engine: engine("other"), same: true };

  it("keeps everything while its Engines still take tests", () => {
    const settled = settleClone(clone, inputs, stub, other);
    expect(settled.sides.dev).toEqual({ engine: "stub", ref: "patch", bench: "1234" });
    expect(settled.sides.base.engine).toBe("other");
    expect(settled.preset).toBe("LTC");
    expect(settled.edits).toEqual(inputs.edits);
    expect(settled.notes).toEqual([]);
  });

  it("keeps an Engine renamed since, or found beyond the list's first page", () => {
    const renamed = { engine: engine("stub-2", ["LTC"]), same: true };
    const settled = settleClone(clone, inputs, renamed, other);
    expect(settled.sides.dev).toEqual({ engine: "stub-2", ref: "patch", bench: "1234" });
    expect(settled.notes).toEqual([]);
  });

  it("replaces Dev's Engine that takes no tests, without its Bench, profile or Preset", () => {
    const replaced = { engine: engine("other"), same: false };
    const settled = settleClone(clone, inputs, replaced, other);
    expect(settled.sides.dev).toEqual({ engine: "other", ref: "patch", bench: "" });
    expect(settled.preset).toBeNull();
    expect(settled.edits).toEqual({});
    expect(settled.notes).toEqual(["Dev's Engine stub takes no new tests, so Dev plays other."]);
  });

  it("replaces Base's Engine the same way, without its Revision", () => {
    const replaced = { engine: engine("stub"), same: false };
    const settled = settleClone(
      { ...clone, base: { engine: "other", ref: "v1", bench: null } },
      inputs,
      stub,
      replaced,
    );
    expect(settled.sides.base).toEqual({ engine: "stub", ref: "", bench: "" });
    expect(settled.notes).toEqual(["Base's Engine other takes no new tests, so Base plays stub."]);
  });

  it("drops a Preset deleted since, so its differences show", () => {
    const settled = settleClone(clone, inputs, { engine: engine("stub"), same: true }, other);
    expect(settled.preset).toBeNull();
    expect(settled.notes).toEqual([
      "stub has no Preset called LTC any more, so the clone uses none.",
    ]);
  });
});

describe("a test's recorded Overrides", () => {
  it("are those of its type, even one equal to the default", () => {
    expect(overriddenPaths("fixed_games", { tc: "10+0.1", elo0: 0, dev: { threads: 2 } })).toEqual(
      new Set(["tc", "dev.threads"]),
    );
  });
});

describe("SPSA defaults", () => {
  const futility: SpsaParameter = {
    name: "Futility",
    kind: "float",
    start: 50,
    min: 0,
    max: 100,
    c_end: 2,
    r_end: 0.25,
  };

  it("keep an Engine's parameters and Perturbation size as given", () => {
    const defaults = { parameters: [futility], pairs_per_perturbation: null, spsa_gamma: 0 };
    const values = fromLayer("engine", defaults);
    expect(values).toEqual(defaults);
    expect(toLayer("engine", values)).toEqual(defaults);
  });

  it("leave the parameters out of the instance's rows, which an Engine gives", () => {
    const paths = (rows: { path: string }[]) => rows.map((row) => row.path);
    expect(paths(layerRows("instance", "spsa"))).not.toContain("parameters");
    expect(paths(layerRows("instance", "spsa"))).toContain("spsa_alpha");
    expect(paths(layerRows("engine", "spsa"))).toContain("parameters");
    const preset = layerRows("preset", "sprt").find((row) => row.path === "parameters");
    expect(preset?.label).toBe("Parameters (SPSA)");
  });

  it("open a clone of an SPSA test with its parameters as an edit", () => {
    const clone: TestClone = {
      type: "spsa",
      dev: null,
      base: null,
      tuned: { engine: "stub", ref: "patch", bench: null },
      preset: null,
      overrides: { parameters: [futility], iterations: 500 },
      title: "",
      description: "",
      original: {},
      changed: [],
    };
    expect(draftOverrides(cloneInputs(clone).edits, "spsa")).toEqual({
      parameters: [futility],
      iterations: 500,
    });
  });
});

describe("extra-options layers", () => {
  it("keeps explicit blank in Engine defaults and Presets, distinct from unset", () => {
    expect(toLayer("engine", { "dev.options": "", "base.options": "Contempt=10" })).toEqual({
      dev: { options: "" },
      base: { options: "Contempt=10" },
    });
    expect(toLayer("preset", { "dev.options": "" })).toEqual({ options: "" });
    expect(fromLayer("preset", { options: "" })).toEqual({ "dev.options": "" });
    expect(toLayer("preset", {})).toEqual({});
    expect(layerRows("instance", "sprt").some((r) => r.path.endsWith(".options"))).toBe(false);
  });
});

describe("adjudication layers", () => {
  it("keep enabled rules and explicit disables distinct from omission", () => {
    const resign = { move_count: 3, score: 600, two_sided: true };
    const draw = { move_number: 34, move_count: 8, score: 20 };
    expect(toLayer("engine", fromLayer("engine", { resign, draw: null }))).toEqual({
      resign,
      draw: null,
    });
    expect(toLayer("preset", fromLayer("preset", { resign: null, draw }))).toEqual({
      resign: null,
      draw,
    });
    expect(toLayer("engine", fromLayer("engine", {}))).toEqual({});
  });
});

describe("a clone of an SPSA test", () => {
  const spsaClone: TestClone = {
    type: "spsa",
    dev: null,
    base: null,
    tuned: { engine: "stub", ref: "patch", bench: 1234 },
    preset: null,
    overrides: { iterations: 100, threads: 2 },
    title: "Tune futility",
    description: "",
    original: { iterations: 100, threads: 1, tc: "10+0.1" },
    changed: ["threads"],
  };
  const stub = { engine: engine("stub"), same: true };

  it("opens its one configuration as Dev, its settings at Dev's paths", () => {
    const inputs = cloneInputs(spsaClone);
    expect(inputs.sides.dev).toEqual({ engine: "stub", ref: "patch", bench: "1234" });
    expect(draftOverrides(inputs.edits, "spsa")).toEqual(spsaClone.overrides);
    expect(inputs.original).toEqual({ iterations: 100, "dev.threads": 1, tc: "10+0.1" });
  });

  it("settles on its one Engine, saying nothing of Base", () => {
    const settled = settleClone(spsaClone, cloneInputs(spsaClone), stub, stub);
    expect(settled.sides.dev.engine).toBe("stub");
    expect(settled.notes).toEqual([]);
  });
});
