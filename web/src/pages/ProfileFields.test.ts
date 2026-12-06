import { describe, expect, it } from "vitest";
import type { BuildProfile } from "@/api/generated/model";
import { draftOf, NEW_PROFILE, profileBody } from "./ProfileFields";

const PROFILE: BuildProfile = {
  name: "default",
  build_dir: "src",
  make_targets: [],
  make_variables: [],
  network_make_variable: "EVALFILE",
  is_default: true,
  reference_nps: null,
  check_bench: true,
  compilers: [{ compiler: "gcc", min_version: null }],
  cpu_flags: [],
  oses: [],
};

describe("the network make variable", () => {
  it("is EVALFILE for a new profile", () => {
    expect(profileBody(NEW_PROFILE).network_make_variable).toBe("EVALFILE");
  });

  it("keeps a custom name", () => {
    const draft = { ...draftOf(PROFILE), network_make_variable: "NNUE_FILE" };
    expect(profileBody(draft).network_make_variable).toBe("NNUE_FILE");
  });

  it("is null when the profile needs none", () => {
    const draft = draftOf({ ...PROFILE, network_make_variable: null });
    expect(draft.network).toBe("none");
    expect(profileBody(draft).network_make_variable).toBeNull();
  });

  it("is null when none is chosen, even with a name typed", () => {
    const draft = { ...draftOf(PROFILE), network: "none" as const };
    expect(profileBody(draft).network_make_variable).toBeNull();
  });

  it("offers EVALFILE when a profile that needed none is switched back", () => {
    const draft = draftOf({ ...PROFILE, network_make_variable: null });
    expect(profileBody({ ...draft, network: "variable" }).network_make_variable).toBe("EVALFILE");
  });
});
