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
    expect(values).toEqual({ tc: "10+0.1", games: null, save_pgns: false, threads: 1 });
    expect(toLayer("instance", values)).toEqual(defaults);
  });

  it("give a Preset one value per per-side setting", () => {
    const settings = { tc: "60+0.6", profile: "tune", threads: 8 };
    const values = fromLayer("preset", settings);
    expect(values).toEqual({ tc: "60+0.6", profile: "tune", threads: 8 });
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
      "book",
      "save_pgns",
      "threads",
      "hash",
    ]);
    expect(paths(layerRows("engine", "fixed_games"))).toContain("base.profile");
    expect(paths(layerRows("engine", "sprt"))).toContain("book");
    expect(paths(layerRows("preset", "sprt"))).toContain("book");
    expect(paths(layerRows("preset", "fixed_games"))).toContain("elo0");
    expect(paths(layerRows("preset", "fixed_games"))).not.toContain("base.threads");
    const spsaInstance = paths(layerRows("instance", "spsa"));
    expect(spsaInstance).toContain("iterations");
    expect(spsaInstance.filter((p) => p === "threads")).toEqual(["threads"]);
    expect(spsaInstance.filter((p) => p === "hash")).toEqual(["hash"]);
  });

  it("let a Preset name one Network, but neither the instance nor an Engine's defaults", () => {
    const paths = (rows: { path: string }[]) => rows.map((row) => row.path);
    const network = layerRows("preset", "sprt").find((row) => row.path === "network");
    expect(network?.label).toBe("Network");
    expect(paths(layerRows("preset", "sprt"))).not.toContain("base.network");
    expect(paths(layerRows("instance", "sprt"))).not.toContain("network");
    expect(paths(layerRows("engine", "sprt")).filter((p) => p.endsWith(".network"))).toEqual([]);
    const sha = "a".repeat(64);
    expect(toLayer("preset", fromLayer("preset", { network: sha }))).toEqual({ network: sha });
    expect(toLayer("preset", fromLayer("preset", { network: null }))).toEqual({ network: null });
  });

  it("name a shared per-side setting without a side", () => {
    const threads = layerRows("instance", "sprt").find((row) => row.path === "threads");
    expect(threads?.label).toBe("Threads");
    const games = layerRows("instance", "sprt").find((row) => row.path === "games");
    expect(games?.label).toBe("Maximum games");
  });
});

describe("validation messages on a layer", () => {
  it("land on the setting they name", () => {
    expect(layerFieldOf("instance", ["body", "threads"])).toBe("threads");
    expect(layerFieldOf("engine", ["body", "base", "profile"])).toBe("base.profile");
    expect(layerFieldOf("engine", ["body", "profile"])).toBe("profile");
    expect(layerFieldOf("preset", ["body", "settings", "profile"])).toBe("profile");
    expect(layerFieldOf("preset", ["body", "settings", "tc"])).toBe("tc");
    expect(layerFieldOf("preset", ["body", "settings", "book"])).toBe("book");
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
    expect(engineInherited("threads", instance, "default")?.value).toBe(1);
  });

  it("are its default Build profile for each side", () => {
    expect(engineInherited("dev.profile", instance, "default")).toEqual({
      source: "engine",
      label: "Default Build profile",
      value: "default",
    });
    expect(engineInherited("profile", instance, "default")).toEqual({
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
      { ...clone, base: { ...clone.base, ref: "v1" } },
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

  it("keep an Engine's parameters, Perturbation size, and shared engine settings for SPSA", () => {
    const defaults = {
      parameters: [futility],
      pairs_per_perturbation: null,
      spsa_gamma: 0,
      profile: "tune",
      threads: 4,
      options: "Contempt=10",
    };
    const values = fromLayer("engine", defaults);
    expect(values).toEqual(defaults);
    expect(toLayer("engine", values, "spsa")).toEqual(defaults);
    const engineRows = layerRows("engine", "spsa").map((row) => row.path);
    expect(engineRows).toEqual(expect.arrayContaining(["profile", "threads", "hash", "options"]));
    expect(engineRows).not.toContain("network");
    expect(engineRows.some((p) => p.startsWith("dev.") || p.startsWith("base."))).toBe(false);
  });

  it("leave the parameters out of the instance's rows, which an Engine gives", () => {
    const paths = (rows: { path: string }[]) => rows.map((row) => row.path);
    expect(paths(layerRows("instance", "spsa"))).not.toContain("parameters");
    expect(paths(layerRows("instance", "spsa"))).toContain("spsa_alpha");
    expect(paths(layerRows("engine", "spsa"))).toContain("parameters");
    const preset = layerRows("preset", "sprt").find((row) => row.path === "parameters");
    expect(preset?.label).toBe("Parameters (SPSA)");
    const profilePreset = layerRows("preset", "sprt").find((row) => row.path === "profile");
    expect(profilePreset?.label).toBe("Build profile");
  });

  it("open and settle a clone of an SPSA test with one shared configuration", () => {
    const spsaClone: TestClone = {
      type: "spsa",
      engine: "stub",
      ref: "patch",
      bench: 1234,
      preset: "LTC",
      overrides: {
        parameters: [futility],
        iterations: 500,
        profile: "tune",
        threads: 4,
        options: "Contempt=5",
      },
      title: "",
      description: "",
      original: {},
      changed: [],
    };
    const inputs = cloneInputs(spsaClone);
    expect(inputs.sides.dev).toEqual({ engine: "stub", ref: "patch", bench: "1234" });
    expect(draftOverrides(inputs.edits, "spsa")).toEqual(spsaClone.overrides);
    expect(overriddenPaths("spsa", spsaClone.overrides)).toEqual(
      new Set(["parameters", "iterations", "profile", "threads", "options"]),
    );

    const kept = settleClone(spsaClone, inputs, {
      engine: engine("stub", ["LTC"]),
      same: true,
    });
    expect(kept.sides.dev).toEqual({ engine: "stub", ref: "patch", bench: "1234" });
    expect(kept.preset).toBe("LTC");
    expect(kept.notes).toEqual([]);

    const missingPreset = settleClone(spsaClone, inputs, {
      engine: engine("stub"),
      same: true,
    });
    expect(missingPreset.preset).toBeNull();
    expect(missingPreset.notes).toEqual([
      "stub has no Preset called LTC any more, so the clone uses none.",
    ]);

    const replaced = settleClone(spsaClone, inputs, {
      engine: engine("other"),
      same: false,
    });
    expect(replaced.sides.dev).toEqual({ engine: "other", ref: "patch", bench: "" });
    expect(replaced.preset).toBeNull();
    expect(draftOverrides(replaced.edits, "spsa")).toEqual({
      parameters: [futility],
      iterations: 500,
      threads: 4,
    });
    expect(replaced.notes).toEqual(["Engine stub takes no new tests, so this test plays other."]);
  });
});

describe("extra-options layers", () => {
  it("keeps explicit blank in Engine defaults and Presets, distinct from unset", () => {
    expect(toLayer("engine", { "dev.options": "", "base.options": "Contempt=10" })).toEqual({
      dev: { options: "" },
      base: { options: "Contempt=10" },
    });
    expect(toLayer("preset", { options: "" })).toEqual({ options: "" });
    expect(fromLayer("preset", { options: "" })).toEqual({ options: "" });
    expect(toLayer("preset", {})).toEqual({});
    expect(layerRows("instance", "sprt").some((r) => r.path.endsWith("options"))).toBe(false);
  });
});
