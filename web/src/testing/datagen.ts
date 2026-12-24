import type { BuildProfile, DatagenRun } from "@/api/generated/model";

/** A Datagen run partway to its target, for tests; `overrides` say what matters in one. */
export function makeRun(overrides: Partial<DatagenRun> = {}): DatagenRun {
  return {
    id: 7,
    state: "running",
    engine: "stub",
    author: "ada",
    revision: { ref: "main", sha: "a".repeat(40), bench: 1234567, bench_typed: false },
    build_profile: "datagen",
    network: { sha256: "b".repeat(64), name: "Main" },
    target_positions: 1_000_000,
    games_per_chunk: 250,
    extra_args: "",
    priority: 0,
    throughput: 100,
    chunks: 2,
    games: 500,
    positions: 68_400,
    data_bytes: 294_912,
    data_deleted: false,
    pause_reason: null,
    workers: 1,
    eta_seconds: 7300,
    blocks: [],
    actions: ["pause", "edit", "finish", "cancel"],
    created_at: "2026-01-01T12:00:00Z",
    finished_at: null,
    ...overrides,
  };
}

/** A Build profile called `name`, for tests. */
export function makeProfile(name: string, overrides: Partial<BuildProfile> = {}): BuildProfile {
  return {
    name,
    build_dir: "src",
    make_targets: [],
    make_variables: [],
    network_make_variable: "EVALFILE",
    is_default: name === "default",
    reference_nps: null,
    check_bench: true,
    compilers: [{ compiler: "gcc", min_version: null }],
    cpu_flags: [],
    oses: [],
    ...overrides,
  };
}
