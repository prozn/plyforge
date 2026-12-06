import type { Network, Side } from "@/api/generated/model";

const SIDE_LABELS: Record<Side, string> = { dev: "Dev", base: "Base" };

/** `a`, `a and b`, `a, b and c`. */
function listed(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
}

/** The sides of a test that play a Network: `Dev`, `Base` or `Dev and Base`. */
export function sidesLabel(sides: Side[]): string {
  return listed(sides.map((side) => SIDE_LABELS[side]));
}

/** What has to happen before a Network may be deleted, or null if nothing does. On an
 * `archived` Engine only live tests count: its default and Presets start none. */
export function blockedReason(
  network: Pick<Network, "in_use_by" | "is_default" | "presets">,
  { archived = false }: { archived?: boolean } = {},
): string | null {
  const steps: string[] = [];
  const tests = network.in_use_by.length;
  if (tests === 1) steps.push("stop the test that uses it");
  if (tests > 1) steps.push(`stop the ${tests} tests that use it`);
  if (!archived && network.is_default) steps.push("choose another default");
  if (!archived && network.presets.length > 0) {
    const noun = network.presets.length === 1 ? "Preset" : "Presets";
    steps.push(`choose another Network in ${noun} ${listed(network.presets)}`);
  }
  if (steps.length === 0) return null;
  const joined = listed(steps);
  return `${joined.charAt(0).toUpperCase()}${joined.slice(1)} before deleting it.`;
}
