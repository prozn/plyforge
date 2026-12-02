import type { Engine } from "@/api/generated/plyforge";

/** The badges an Engine shows in the list and on its page. */
export function EngineBadges({ engine }: { engine: Engine }) {
  if (engine.archived_at === null) return null;
  return (
    <span className="bg-muted text-muted-foreground rounded px-1.5 py-0.5 text-xs">Archived</span>
  );
}
