import type { BuildProfile, Engine, ScaleMethod } from "@/api/generated/plyforge";

/** The Engine's default Build profile: the one tests use for now. */
export function defaultProfile(engine: Engine): BuildProfile | undefined {
  return engine.build_profiles.find((profile) => profile.is_default);
}

/** The Reference NPS a test of the Engine snapshots: its default profile's, or its own. */
export function referenceNps(engine: Engine): number {
  return defaultProfile(engine)?.reference_nps ?? engine.reference_nps;
}

/** Whether tests of the Engine need each side's bench up front. */
export function checksBench(engine: Engine): boolean {
  return defaultProfile(engine)?.check_bench ?? true;
}

/** Whose bench speed gives the NPS factor, in the form and on the test page. */
export const SCALE_METHOD_LABELS: Record<ScaleMethod, string> = {
  base: "Base",
  dev: "Dev",
  mean: "Mean of both",
};
