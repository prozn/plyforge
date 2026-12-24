import { describe, expect, it } from "vitest";
import type { AuditEntry } from "@/api/generated/model";
import { ACTION_LABELS, actorLabel, entryDetail } from "./auditLabels";

function entry(overrides: Partial<AuditEntry>): AuditEntry {
  return {
    id: 1,
    at: "2026-01-01T12:00:00Z",
    actor: "ada",
    token_label: null,
    action: "test.created",
    subject_type: "test",
    subject_id: "7",
    subject_label: "stub patch vs main",
    details: {},
    ...overrides,
  };
}

describe("entryDetail", () => {
  it("counts what a `plyforge access` command took back", () => {
    const revoked = entry({
      action: "instance.tokens_revoked",
      actor: null,
      subject_type: "instance",
      details: { api_tokens: 1, worker_tokens: 2 },
    });
    expect(entryDetail(revoked)).toBe("1 API token, 2 worker tokens");
  });

  it("says what a Datagen run's edit changed and what finished it", () => {
    const edited = entry({
      action: "datagen_run.edited",
      details: {
        target_positions: { from: 1_000_000, to: 2_000_000 },
        extra_args: { from: "", to: "--nodes 5000" },
        priority: { from: 0, to: 5 },
      },
    });
    const atTarget = entry({
      action: "datagen_run.finished",
      actor: null,
      details: { positions: 2_000_123 },
    });

    expect(entryDetail(edited)).toBe(
      "Target positions 1,000,000 → 2,000,000, extra arguments none → --nodes 5000, priority 0 → 5",
    );
    expect(entryDetail(atTarget)).toBe("At its target, with 2,000,123 positions");
    const dataDeleted = entry({
      action: "datagen_run.training_data_deleted",
      details: { bytes: 294_912 },
    });
    expect(ACTION_LABELS[dataDeleted.action]).toBe("Training data deleted");
    expect(entryDetail(dataDeleted)).toBe("288 KB");
    const notRestored = entry({
      action: "datagen_run.cancelled",
      actor: null,
      details: { reason: "training_data_not_restored" },
    });
    expect(entryDetail(notRestored)).toBe("Its Training data wasn't in the restored backup");
    const atCap = entry({
      action: "datagen_run.paused",
      actor: null,
      details: { reason: "training_data_cap" },
    });
    expect(entryDetail(atCap)).toBe("Training data cap reached");
    expect(entryDetail({ ...atCap, actor: "ada", details: {} })).toBe("");
    expect(entryDetail({ ...atTarget, actor: "ada", details: {} })).toBe("");
  });

  it("quotes a created test's title, if it has one", () => {
    const titled = entry({ details: { priority: 0, throughput: 100, title: "Faster movegen" } });
    expect(entryDetail(titled)).toBe("“Faster movegen”");
    expect(entryDetail(entry({ details: { priority: 0, throughput: 100 } }))).toBe("");
  });

  it("says only that a webhook's URL changed, never what it is", () => {
    const edit = entry({
      action: "webhook.edited",
      subject_type: "webhook",
      details: { name: { from: "chat", to: "alerts" }, url: "set" },
    });
    expect(entryDetail(edit)).toBe("Name chat → alerts, URL changed");
  });

  it("names what an Engine edit changed", () => {
    const edit = entry({
      action: "engine.edited",
      subject_type: "engine",
      details: {
        slug: { from: "stub", to: "stubby" },
        reference_nps: { from: 1000000, to: 2000000 },
      },
    });

    expect(entryDetail(edit)).toBe("Slug stub → stubby, Reference NPS 1,000,000 → 2,000,000");
  });

  it("names the Build profile an edit changed, with its compilers and flags", () => {
    const edit = entry({
      action: "build_profile.edited",
      subject_type: "engine",
      details: {
        profile: "tune",
        compilers: {
          from: [{ compiler: "gcc", min_version: null }],
          to: [
            { compiler: "clang", min_version: "15" },
            { compiler: "gcc", min_version: null },
          ],
        },
        cpu_flags: { from: [], to: ["avx2", "bmi2"] },
      },
    });

    expect(entryDetail(edit)).toBe(
      "tune: Compilers gcc → clang 15+ then gcc, CPU flags none → avx2 bmi2",
    );
  });

  it("names the test type whose defaults changed, and each side's settings", () => {
    const change = entry({
      action: "engine.defaults_changed",
      subject_type: "engine",
      details: {
        type: "sprt",
        tc: { from: null, to: "60+0.6" },
        "dev.threads": { from: 1, to: 4 },
      },
    });

    expect(entryDetail(change)).toBe("SPRT: Time control none → 60+0.6, Dev threads 1 → 4");
  });

  it("shows a default Book by its short hash", () => {
    const change = entry({
      action: "instance.defaults_changed",
      subject_type: "instance",
      details: { type: "fixed_games", book: { from: null, to: "a".repeat(64) } },
    });

    expect(entryDetail(change)).toBe("Fixed-games: Book none → aaaaaaaaaaaa");
  });

  it("formats resign and draw adjudication changes in defaults", () => {
    const change = entry({
      action: "instance.defaults_changed",
      subject_type: "instance",
      details: {
        type: "sprt",
        resign: { from: null, to: { move_count: 3, score: 600, two_sided: true } },
        draw: { from: { move_number: 34, move_count: 8, score: 20 }, to: null },
      },
    });

    expect(entryDetail(change)).toBe(
      "SPRT: Resign adjudication none → 3 moves, 600 cp, two-sided, draw adjudication move 34, 8 moves, 20 cp → none",
    );
  });

  it("distinguishes SPRT alpha from SPSA alpha in a Preset edit and shortens sided Network hashes", () => {
    const presetEdit = entry({
      action: "preset.edited",
      subject_type: "engine",
      details: {
        preset: "LTC",
        alpha: { from: 0.05, to: 0.01 },
        spsa_alpha: { from: 0.602, to: 0.5 },
      },
    });
    const engineEdit = entry({
      action: "engine.defaults_changed",
      subject_type: "engine",
      details: {
        type: "sprt",
        "dev.network": { from: null, to: "ab".repeat(32) },
      },
    });

    expect(entryDetail(presetEdit)).toBe("LTC: Α 0.05 → 0.01, SPSA α 0.602 → 0.5");
    expect(entryDetail(engineEdit)).toBe("SPRT: Dev Network none → abababababab");
  });

  it("names a Preset, with what it was given", () => {
    const created = entry({
      action: "preset.created",
      subject_type: "engine",
      details: { preset: "LTC", tc: { from: null, to: "60+0.6" } },
    });
    const removed = entry({
      action: "preset.deleted",
      subject_type: "engine",
      details: { preset: "LTC" },
    });

    expect(entryDetail(created)).toBe("LTC: Time control none → 60+0.6");
    expect(entryDetail(removed)).toBe("LTC");
  });

  it("says which defaults and Presets a profile rename carried into", () => {
    const edit = entry({
      action: "build_profile.edited",
      subject_type: "engine",
      details: {
        profile: "tune",
        name: { from: "tune", to: "tuning" },
        renamed_in: {
          "SPRT defaults": { "base.profile": { from: "tune", to: "tuning" } },
          "Preset LTC": { profile: { from: "tune", to: "tuning" } },
        },
      },
    });

    expect(entryDetail(edit)).toBe("tune: Name tune → tuning, also in SPRT defaults, Preset LTC");
  });

  it("gives each setting an edit changed, old and new", () => {
    const edit = entry({
      action: "test.edited",
      details: {
        priority: { from: 0, to: 5 },
        throughput: { from: 100, to: 150 },
      },
    });

    expect(entryDetail(edit)).toBe("Priority 0 → 5, throughput 100 → 150");
  });

  it("gives a verdict and the pairs it was reached on", () => {
    const verdict = entry({
      action: "test.verdict",
      actor: null,
      details: { verdict: "passed", pairs: 1234, llr: 2.95 },
    });

    expect(entryDetail(verdict)).toBe("Passed after 1,234 pairs");
  });

  it("names the worker Blocked and why, and how it was let back", () => {
    const blocked = entry({
      action: "test.worker_blocked",
      details: { worker_id: "x", worker: "box-1", reason: "bench_mismatch" },
    });
    const restarted = entry({
      action: "test.worker_unblocked",
      details: { worker_id: "x", worker: "box-1", by: "restart" },
    });
    const retried = entry({
      action: "test.worker_unblocked",
      details: { worker_id: "x", worker: "box-1", by: "retry" },
    });

    const fromRun = entry({
      action: "datagen_run.worker_blocked",
      subject_type: "datagen_run",
      details: { worker_id: "x", worker: "box-1", reason: "datagen_failed" },
    });

    const badChunk = entry({
      action: "datagen_run.worker_blocked",
      subject_type: "datagen_run",
      details: {
        worker_id: "x",
        worker: "box-1",
        reason: "chunk_invalid",
        detail: "Chunk 7: The file is empty.",
      },
    });

    expect(entryDetail(badChunk)).toBe("box-1: failed the checks (Chunk 7: The file is empty.)");
    expect(entryDetail(blocked)).toBe("box-1: bench mismatch");
    expect(entryDetail(fromRun)).toBe("box-1: datagen failed");
    expect(entryDetail(restarted)).toBe("box-1, when it restarted");
    expect(entryDetail(retried)).toBe("box-1, by a retry");
  });

  it("gives the reason a worker was disabled or re-enabled, and at which level", () => {
    const byApprover = entry({
      action: "worker.disabled",
      details: { reason: "flaky RAM", level: "approver" },
    });
    const byOwner = entry({
      action: "worker.enabled",
      details: { reason: "taking it home", level: "owner" },
    });

    expect(entryDetail(byApprover)).toBe("“flaky RAM”, as an approver");
    expect(entryDetail(byOwner)).toBe("“taking it home”, as its owner");
  });

  it("marks a credential set without showing it", () => {
    const settings = entry({
      action: "instance.settings_changed",
      subject_type: "instance",
      details: {
        open_registration: { from: false, to: true },
        github_client_id: { from: null, to: "Iv1.abc" },
        github_client_secret: "set",
      },
    });

    expect(entryDetail(settings)).toBe(
      "Open registration off → on, GitHub client ID none → Iv1.abc, GitHub client secret set",
    );
  });

  it("says how an account joined and what its role became", () => {
    const joined = entry({
      action: "user.registered",
      details: { via: "invite", role: "approver", github: true },
    });
    const pending = entry({
      action: "user.registered",
      details: { via: "open", role: "member", github: false },
    });
    const role = entry({
      action: "user.role_changed",
      details: { role: { from: "member", to: "admin" } },
    });

    const permitted = { role: "member", datagen_permission: true };
    const invited = entry({ action: "invite.created", details: permitted });
    const joinedPermitted = entry({
      action: "user.registered",
      details: { via: "invite", github: false, ...permitted },
    });

    expect(entryDetail(invited)).toBe("As Member, with the datagen permission");
    expect(entryDetail(joinedPermitted)).toBe("By Invite as Member, with the datagen permission");
    expect(entryDetail(joined)).toBe("By Invite as Approver, with GitHub");
    expect(entryDetail(pending)).toBe("Awaiting approval");
    expect(entryDetail(role)).toBe("Role Member → Admin");
  });

  it("sums up a deleted test from its snapshot", () => {
    const deleted = entry({
      action: "test.deleted",
      details: {
        id: 7,
        state: "finished",
        verdict: "failed",
        results: { games: 400, wins: 90, losses: 110, draws: 200 },
      },
    });
    const queued = entry({ action: "test.deleted", details: { id: 8, state: "pending" } });

    expect(entryDetail(deleted)).toBe("#7, finished, failed, 400 games");
    expect(entryDetail(queued)).toBe("#8, queued");
  });

  it("lists a worker's pins before and after", () => {
    const pins = entry({
      action: "worker.pins_changed",
      details: { engines: { from: [], to: ["stub"] } },
    });

    expect(entryDetail(pins)).toBe("Engine pins Any Engine → stub");
  });

  it("names the GitHub account linked or unlinked", () => {
    const linked = entry({ action: "user.github_linked", details: { github: "gracehopper" } });

    expect(entryDetail(linked)).toBe("GitHub account gracehopper");
  });

  it("gives an API token's scope and when it expires", () => {
    const read = entry({
      action: "api_token.created",
      details: { scope: "read", expires_at: "2026-04-01T12:00:00Z" },
    });
    // The server sends `expires_at: null`, which the generated JsonValue can't hold at
    // the top level; a missing expiry reads the same.
    const write = entry({ action: "api_token.created", details: { scope: "write" } });

    expect(entryDetail(read)).toBe("Read-only, expires 2026-04-01");
    expect(entryDetail(write)).toBe("Read and write, never expires");
  });

  it("gives a Book's format, positions, variant and source", () => {
    const pgn = entry({
      action: "book.created",
      details: { format: "pgn", positions: 1, variant: "frc", source: "book.pgn" },
    });
    const epd = entry({
      action: "book.created",
      details: { format: "epd", positions: 12000, variant: "standard", source: "https://x.test/b" },
    });

    expect(entryDetail(pgn)).toBe("PGN, 1 position, FRC, from book.pgn");
    expect(entryDetail(epd)).toBe("EPD, 12,000 positions, Standard, from https://x.test/b");
  });

  it("gives a restored Book's change of state and, if the upload named it, its file", () => {
    const restored = entry({
      action: "book.restored",
      details: { state: { from: "missing", to: "live" }, source: "book.epd.gz" },
    });
    const unnamed = entry({
      action: "book.restored",
      details: { state: { from: "deleted", to: "live" } },
    });

    expect(ACTION_LABELS[restored.action]).toBe("Book restored");
    expect(entryDetail(restored)).toBe("File missing → Live, from book.epd.gz");
    expect(entryDetail(unnamed)).toBe("Deleted → Live");
  });

  it("gives a new Datagen run's target", () => {
    const created = entry({
      action: "datagen_run.created",
      subject_type: "datagen_run",
      details: { target_positions: 1_000_000 },
    });

    expect(ACTION_LABELS[created.action]).toBe("Datagen run created");
    expect(entryDetail(created)).toBe("Target 1,000,000 positions");
    const urgent = { target_positions: 1_000_000, priority: 5, throughput: 100 };
    expect(entryDetail({ ...created, details: urgent })).toBe(
      "Target 1,000,000 positions, priority 5",
    );
    expect(entryDetail({ ...created, details: { ...urgent, priority: 0 } })).toBe(
      "Target 1,000,000 positions",
    );
  });

  it("gives a Network's Engine, size and source", () => {
    const added = entry({
      action: "network.created",
      subject_type: "network",
      details: { engine: "stub", sha256: "a".repeat(64), size: 1536, source: "nn.bin" },
    });

    expect(ACTION_LABELS[added.action]).toBe("Network added");
    expect(entryDetail(added)).toBe("stub, 1.5 KB, from nn.bin");
  });

  it("gives a restored Network's Engine, change of state and, if named, its file", () => {
    const restored = entry({
      action: "network.restored",
      subject_type: "network",
      details: { engine: "stub", state: { from: "missing", to: "live" }, source: "nn.bin" },
    });

    expect(ACTION_LABELS[restored.action]).toBe("Network restored");
    expect(entryDetail(restored)).toBe("stub: File missing → Live, from nn.bin");
  });

  it("gives a deleted Network's Engine, change of state and whether it stopped being the default", () => {
    const deleted = entry({
      action: "network.deleted",
      subject_type: "network",
      details: { engine: "stub", state: { from: "live", to: "deleted" } },
    });
    const wasDefault = entry({
      action: "network.deleted",
      subject_type: "network",
      details: {
        engine: "stub",
        state: { from: "live", to: "deleted" },
        is_default: { from: true, to: false },
      },
    });

    expect(ACTION_LABELS[deleted.action]).toBe("Network deleted");
    expect(entryDetail(deleted)).toBe("stub: Live → Deleted");
    expect(entryDetail(wasDefault)).toBe("stub: Live → Deleted, no longer the default");
  });

  it("gives an Engine's default Network before and after by short hash, or none", () => {
    const moved = entry({
      action: "engine.default_network_set",
      subject_type: "engine",
      details: { default_network: { from: null, to: "ab".repeat(32) } },
    });

    expect(ACTION_LABELS[moved.action]).toBe("Default Network set");
    expect(entryDetail(moved)).toBe("Default Network none → abababababab");
  });

  it("gives a Preset's Network before and after by short hash", () => {
    const changed = entry({
      action: "preset.edited",
      subject_type: "engine",
      details: { preset: "LTC", network: { from: "ab".repeat(32), to: null } },
    });

    expect(entryDetail(changed)).toBe("LTC: Network abababababab → none");
  });

  it("gives a deleted Book's change of state", () => {
    const deleted = entry({
      action: "book.deleted",
      subject_type: "book",
      details: { state: { from: "live", to: "deleted" } },
    });

    expect(ACTION_LABELS[deleted.action]).toBe("Book deleted");
    expect(entryDetail(deleted)).toBe("Live → Deleted");
  });

  it("is empty for an entry that needs no detail", () => {
    expect(entryDetail(entry({ action: "test.paused" }))).toBe("");
  });
});

describe("actorLabel", () => {
  it("names the instance when nobody did it, and the write token used", () => {
    expect(actorLabel(entry({ actor: null }))).toBe("Instance");
    expect(actorLabel(entry({ token_label: "ci" }))).toBe("ada (token ci)");
  });
});
