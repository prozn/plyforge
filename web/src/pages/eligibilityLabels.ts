import type { Eligibility } from "@/api/generated/plyforge";
import { count } from "@/lib/format";

/** How many active workers could play a test, warning when none could. */
export function eligibilitySummary(eligibility: Eligibility): { text: string; warning: boolean } {
  const { active, qualifying } = eligibility;
  if (active === 0) {
    return { text: "No worker is active. The test waits until one can play it.", warning: true };
  }
  const workers = active === 1 ? "active worker" : "active workers";
  if (qualifying === 0) {
    return {
      text: `None of the ${count(active)} ${workers} can play this test. It waits until one can.`,
      warning: true,
    };
  }
  return {
    text: `${count(qualifying)} of ${count(active)} ${workers} can play this test.`,
    warning: false,
  };
}
