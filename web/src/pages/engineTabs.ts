// The Engine page's tabs, kept in its URL's ?tab= so a link or a reload opens the same one.

export const ENGINE_TABS = [
  { key: "overview", label: "Overview", short: "Overview" },
  { key: "builds", label: "Build profiles & Networks", short: "Profiles & Networks" },
  { key: "defaults", label: "Default settings", short: "Defaults" },
] as const;

export type EngineTab = (typeof ENGINE_TABS)[number]["key"];

/** The tab a ?tab= value names; Overview, the first, is left out of the URL. */
export function engineTabParam(value: unknown): Exclude<EngineTab, "overview"> | undefined {
  return value === "builds" || value === "defaults" ? value : undefined;
}
