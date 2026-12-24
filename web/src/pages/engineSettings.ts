import { ApiProblem } from "@/api/fetcher";
import type {
  AcceptedCompiler,
  BuildProfile,
  Engine,
  EngineTests,
  ScaleMethod,
  User,
} from "@/api/generated/model";

/** The Engine's Build profile called `name`, or its default one when `name` is null. */
export function profileNamed(engine: Engine, name: string | null): BuildProfile | undefined {
  return engine.build_profiles.find((profile) =>
    name === null ? profile.is_default : profile.name === name,
  );
}

/** The Build profile a Datagen run of the Engine builds unless it picks another. */
export function datagenProfile(engine: Engine): BuildProfile | undefined {
  return profileNamed(engine, engine.datagen_build_profile);
}

/** The Reference NPS a test snapshots from its Dev profile: the profile's, or the Engine's. */
export function referenceNps(engine: Engine, profile: BuildProfile | undefined): number {
  return profile?.reference_nps ?? engine.reference_nps;
}

/** Whether a side built with `profile` needs its bench up front. */
export function checksBench(profile: BuildProfile | undefined): boolean {
  return profile?.check_bench ?? true;
}

/** Make targets or variables as typed, one per word. */
export function parseMakeWords(text: string): string[] {
  return text.split(/\s+/).filter((word) => word !== "");
}

/** How a profile runs make, such as `cd src && make profile-build TUNE=1`. */
export function makeCommand(
  profile: Pick<BuildProfile, "build_dir" | "make_targets" | "make_variables">,
): string {
  return [
    "cd",
    profile.build_dir,
    "&&",
    "make",
    ...profile.make_targets,
    ...profile.make_variables,
  ].join(" ");
}

/** Compilers in order of preference, such as `gcc → clang 15+`. */
export function compilersLabel(compilers: AcceptedCompiler[]): string {
  return compilers
    .map((c) => (c.min_version ? `${c.compiler} ${c.min_version}+` : c.compiler))
    .join(" → ");
}

/** What a profile needs of a worker beyond a compiler: its OSes and CPU flags. */
export function requiresLabel(profile: Pick<BuildProfile, "oses" | "cpu_flags">): string {
  const parts = [];
  if (profile.oses.length > 0) parts.push(profile.oses.join("/"));
  if (profile.cpu_flags.length > 0) parts.push(profile.cpu_flags.join(" "));
  return parts.length > 0 ? parts.join(" · ") : "Any worker";
}

/** Such as `1 running · 2 queued · 14 tests`, leaving out what is none. */
export function testCountsLabel(tests: EngineTests): string {
  const parts = [];
  if (tests.running > 0) parts.push(`${tests.running} running`);
  if (tests.queued > 0) parts.push(`${tests.queued} queued`);
  parts.push(tests.total === 1 ? "1 test" : `${tests.total} tests`);
  return parts.join(" · ");
}

/** The Engine's Owners, approvers and admins edit it. */
export function mayEditEngine(engine: Engine, viewer: Pick<User, "username" | "role">): boolean {
  return engine.owners.includes(viewer.username) || viewer.role !== "member";
}

/** An Owner may step down; approvers may remove anyone. The last Owner stays. */
export function mayRemoveOwner(
  engine: Engine,
  owner: string,
  viewer: Pick<User, "username" | "role">,
): boolean {
  if (engine.owners.length < 2) return false;
  return owner === viewer.username || viewer.role !== "member";
}

/** Whose bench speed gives the NPS factor, in the form and on the test page. */
export const SCALE_METHOD_LABELS: Record<ScaleMethod, string> = {
  base: "Base",
  dev: "Dev",
  mean: "Mean of both",
};

/** Whether saving a credential failed only because it couldn't be verified read-only,
 * so the form asks the person to confirm it. */
export function needsConfirming(error: Error | null): boolean {
  return error instanceof ApiProblem && error.type === "credential-unverified";
}

/** What the test form's Engine link resolved to: still loading, an Engine, or nothing. */
export type LinkedEngine = "loading" | "missing" | Engine;

/**
 * The Engine the test form starts on, and a note when the Engine a link named can't be
 * used. It may be one beyond the form's list, which holds only the first page. `chosen` is the one picked in the form; `linked` the slug in the link, which
 * may be one the Engine was renamed from; `lookup` what that slug resolves to, after any
 * rename. Undefined while the link is still being looked up.
 */
export function startingEngine(
  items: Engine[],
  chosen: string | null,
  linked: string | undefined,
  lookup: LinkedEngine,
): { engine: Engine | undefined; notice: string | null } {
  const bySlug = (slug: string) => items.find((engine) => engine.slug === slug);
  if (chosen !== null) return { engine: bySlug(chosen) ?? items[0], notice: null };
  if (linked === undefined) return { engine: items[0], notice: null };
  const listed = bySlug(linked);
  if (listed) return { engine: listed, notice: null };
  if (lookup === "loading") return { engine: undefined, notice: null };
  if (lookup === "missing") {
    return { engine: items[0], notice: `No Engine is called ${linked}. Pick one below.` };
  }
  if (lookup.archived_at === null) {
    // Renamed, or beyond the list's first page: start on it all the same.
    return { engine: bySlug(lookup.slug) ?? lookup, notice: null };
  }
  return {
    engine: items[0],
    notice: `${lookup.name} is archived, so it takes no new tests. Pick another Engine below.`,
  };
}
