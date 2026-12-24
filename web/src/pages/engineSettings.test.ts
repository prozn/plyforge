import { describe, expect, it } from "vitest";
import { ApiProblem } from "@/api/fetcher";
import type { BuildProfile, Engine } from "@/api/generated/model";
import {
  checksBench,
  compilersLabel,
  makeCommand,
  mayEditEngine,
  mayRemoveOwner,
  needsConfirming,
  parseMakeWords,
  profileNamed,
  referenceNps,
  requiresLabel,
  startingEngine,
  testCountsLabel,
} from "./engineSettings";

function profile(name: string, overrides: Partial<BuildProfile> = {}): BuildProfile {
  return {
    name,
    build_dir: "src",
    make_targets: [],
    make_variables: [],
    network_make_variable: "EVALFILE",
    is_default: false,
    reference_nps: null,
    check_bench: true,
    compilers: [{ compiler: "gcc", min_version: null }],
    cpu_flags: [],
    oses: [],
    ...overrides,
  };
}

const ENGINE: Engine = {
  slug: "stub",
  name: "Stub",
  repo_url: "https://example.com/stub.git",
  default_base_ref: "main",
  reference_nps: 1_000_000,
  datagen_command: null,
  datagen_extra_args: "",
  datagen_build_profile: null,
  build_profiles: [
    profile("release", { is_default: true }),
    profile("tune", { reference_nps: 400_000, check_bench: false }),
  ],
  presets: [],
  owners: ["ada", "bob"],
  forks: [],
  credential_set_at: null,
  archived_at: null,
  tests: { running: 0, queued: 0, total: 0, last_created_at: null },
};

describe("profileNamed", () => {
  it("finds the default profile when no name is chosen", () => {
    expect(profileNamed(ENGINE, null)?.name).toBe("release");
    expect(profileNamed(ENGINE, "tune")?.name).toBe("tune");
    expect(profileNamed(ENGINE, "gone")).toBeUndefined();
  });
});

describe("referenceNps and checksBench", () => {
  it("fall back to the Engine's Reference NPS and to checking benches", () => {
    expect(referenceNps(ENGINE, profileNamed(ENGINE, null))).toBe(1_000_000);
    expect(referenceNps(ENGINE, profileNamed(ENGINE, "tune"))).toBe(400_000);
    expect(checksBench(profileNamed(ENGINE, "tune"))).toBe(false);
    expect(checksBench(undefined)).toBe(true);
  });
});

describe("makeCommand", () => {
  it("runs make with the targets, then the variables", () => {
    expect(
      makeCommand({ build_dir: "src", make_targets: ["profile-build"], make_variables: ["A=1"] }),
    ).toBe("cd src && make profile-build A=1");
    expect(makeCommand({ build_dir: ".", make_targets: [], make_variables: [] })).toBe(
      "cd . && make",
    );
  });
});

describe("parseMakeWords", () => {
  it("splits the typed make targets or variables on whitespace", () => {
    expect(parseMakeWords("  TUNE=1   PGO=off\n")).toEqual(["TUNE=1", "PGO=off"]);
    expect(parseMakeWords("")).toEqual([]);
  });
});

describe("compilersLabel", () => {
  it("lists compilers in order of preference with their minimum versions", () => {
    expect(
      compilersLabel([
        { compiler: "clang", min_version: "15" },
        { compiler: "gcc", min_version: null },
      ]),
    ).toBe("clang 15+ → gcc");
  });
});

describe("requiresLabel", () => {
  it("names the operating systems and CPU flags, or any worker", () => {
    expect(requiresLabel({ oses: ["linux", "macos"], cpu_flags: ["avx2", "bmi2"] })).toBe(
      "linux/macos · avx2 bmi2",
    );
    expect(requiresLabel({ oses: [], cpu_flags: [] })).toBe("Any worker");
  });
});

describe("testCountsLabel", () => {
  it("leaves out states with no tests", () => {
    expect(testCountsLabel({ running: 1, queued: 2, total: 14, last_created_at: null })).toBe(
      "1 running · 2 queued · 14 tests",
    );
    expect(testCountsLabel({ running: 0, queued: 0, total: 1, last_created_at: null })).toBe(
      "1 test",
    );
  });
});

describe("mayEditEngine and mayRemoveOwner", () => {
  it("lets Owners and approvers edit", () => {
    expect(mayEditEngine(ENGINE, { username: "bob", role: "member" })).toBe(true);
    expect(mayEditEngine(ENGINE, { username: "carol", role: "member" })).toBe(false);
    expect(mayEditEngine(ENGINE, { username: "carol", role: "approver" })).toBe(true);
  });

  it("lets an Owner step down, and approvers remove anyone but the last Owner", () => {
    expect(mayRemoveOwner(ENGINE, "bob", { username: "bob", role: "member" })).toBe(true);
    expect(mayRemoveOwner(ENGINE, "ada", { username: "bob", role: "member" })).toBe(false);
    expect(mayRemoveOwner(ENGINE, "ada", { username: "carol", role: "approver" })).toBe(true);
    const alone = { ...ENGINE, owners: ["ada"] };
    expect(mayRemoveOwner(alone, "ada", { username: "ada", role: "admin" })).toBe(false);
  });
});

describe("needsConfirming", () => {
  it("asks for confirmation only when the credential couldn't be verified", () => {
    const problem = (type: string) => new ApiProblem({ type, title: "Unprocessable", status: 422 });
    expect(needsConfirming(problem("credential-unverified"))).toBe(true);
    expect(needsConfirming(problem("repo-unreachable"))).toBe(false);
    expect(needsConfirming(null)).toBe(false);
  });
});

describe("startingEngine", () => {
  const other: Engine = { ...ENGINE, slug: "other", name: "Other" };
  const items = [other, ENGINE];

  it("starts on the first Engine, or the one picked", () => {
    expect(startingEngine(items, null, undefined, "missing").engine?.slug).toBe("other");
    expect(startingEngine(items, "stub", "other", "missing").engine?.slug).toBe("stub");
  });

  it("starts on the linked Engine, under its new slug if it was renamed", () => {
    expect(startingEngine(items, null, "stub", "loading")).toEqual({
      engine: ENGINE,
      notice: null,
    });
    expect(startingEngine(items, null, "old-stub", ENGINE)).toEqual({
      engine: ENGINE,
      notice: null,
    });
  });

  it("starts on a linked Engine beyond the list's first page", () => {
    const later: Engine = { ...ENGINE, slug: "later", name: "Later" };
    expect(startingEngine(items, null, "later", later)).toEqual({ engine: later, notice: null });
  });

  it("waits while the link is looked up, rather than starting on another Engine", () => {
    expect(startingEngine(items, null, "old-stub", "loading").engine).toBeUndefined();
  });

  it("says why it can't start on an archived or unknown Engine", () => {
    const archived = { ...ENGINE, slug: "gone", name: "Gone", archived_at: "2026-01-01T12:00:00Z" };
    expect(startingEngine(items, null, "gone", archived)).toEqual({
      engine: other,
      notice: "Gone is archived, so it takes no new tests. Pick another Engine below.",
    });
    expect(startingEngine(items, null, "nope", "missing")).toEqual({
      engine: other,
      notice: "No Engine is called nope. Pick one below.",
    });
  });
});
