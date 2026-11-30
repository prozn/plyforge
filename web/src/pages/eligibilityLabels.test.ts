import { describe, expect, it } from "vitest";
import type { Eligibility, WorkerEligibility } from "@/api/generated/plyforge";
import { eligibilitySummary } from "./eligibilityLabels";

function worker(name: string, unmet: WorkerEligibility["unmet"] = []): WorkerEligibility {
  return { id: `id-${name}`, name, owner: "ada", os: "linux", threads: 4, unmet };
}

function eligibility(workers: WorkerEligibility[]): Eligibility {
  return {
    active: workers.length,
    qualifying: workers.filter((w) => w.unmet.length === 0).length,
    workers,
  };
}

const NO_CLANG = { requirement: "compiler", detail: "Has no clang; it has gcc 15.2.0." } as const;

describe("eligibilitySummary", () => {
  it("counts the active workers that qualify", () => {
    const summary = eligibilitySummary(eligibility([worker("a"), worker("b", [NO_CLANG])]));

    expect(summary).toEqual({ text: "1 of 2 active workers can play this test.", warning: false });
  });

  it("warns when no active worker qualifies", () => {
    const summary = eligibilitySummary(eligibility([worker("b", [NO_CLANG])]));

    expect(summary).toEqual({
      text: "None of the 1 active worker can play this test. It waits until one can.",
      warning: true,
    });
  });

  it("warns when no worker is active", () => {
    expect(eligibilitySummary(eligibility([]))).toEqual({
      text: "No worker is active. The test waits until one can play it.",
      warning: true,
    });
  });
});
