import { describe, expect, it } from "vitest";
import type { TestClone } from "@/api/generated/model";
import {
  changedSince,
  cloneInputs,
  engineInherited,
  fromLayer,
  layerFieldOf,
  layerRows,
  overriddenPaths,
  toLayer,
} from "./defaultsLayers";
import { draftOverrides } from "./newTestForm";

describe("layer values", () => {
  it("read an Engine's defaults by path and write them back", () => {
    const defaults = { elo1: 3, dev: { threads: 2 }, base: { profile: "tune" } };
    const values = fromLayer("engine", defaults);
    expect(values).toEqual({ elo1: 3, "dev.threads": 2, "base.profile": "tune" });
    expect(toLayer("engine", values)).toEqual(defaults);
  });

  it("give the instance's threads to both sides as one setting", () => {
    const defaults = { tc: "10+0.1", games: null, threads: 1 };
    const values = fromLayer("instance", defaults);
    expect(values).toEqual({ tc: "10+0.1", games: null, "dev.threads": 1 });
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
      "dev.threads",
    ]);
    expect(paths(layerRows("engine", "fixed_games"))).toContain("base.profile");
    expect(paths(layerRows("preset", "fixed_games"))).toContain("elo0");
    expect(paths(layerRows("preset", "fixed_games"))).not.toContain("base.threads");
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
      label: "Default profile",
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
    // A setting the original's type didn't have has nothing to differ from.
    expect(changedSince(clone.original, "elo1", 3)).toBeUndefined();
  });
});

describe("a test's recorded Overrides", () => {
  it("are those of its type, even one equal to the default", () => {
    expect(overriddenPaths("fixed_games", { tc: "10+0.1", elo0: 0, dev: { threads: 2 } })).toEqual(
      new Set(["tc", "dev.threads"]),
    );
  });
});
