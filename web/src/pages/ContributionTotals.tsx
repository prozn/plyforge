// The contribution strip that leads the user and worker pages.
import type { Contribution } from "@/api/generated/model";
import { statLabel, statValue } from "@/components/ui/stat";
import { count } from "@/lib/format";
import { cn } from "@/lib/utils";

/** Test games over the last 30 days, the Leaderboard's measure, beside a bar for each day;
 * then the shorter and longer totals, CPU-hours and, on a user page, the positions their
 * workers generated. */
export function ContributionTotals({
  totals,
  positions,
}: {
  totals: Contribution;
  positions?: number;
}) {
  const minor: [string, number][] = [
    ["Last 7 days", totals.games_7d],
    ["All time", totals.games],
    ["CPU-hours", Math.round(totals.cpu_hours)],
  ];
  if (positions !== undefined) minor.push(["Positions generated", positions]);
  return (
    <section
      className="bg-card grid gap-x-8 gap-y-4 rounded-lg border px-4 py-3 md:grid-cols-[auto_minmax(0,1fr)_auto] md:items-end"
      data-testid="contribution"
    >
      <div>
        <div className={statLabel}>Games, last 30 days</div>
        <div className={cn(statValue, "text-4xl")}>{count(totals.games_30d)}</div>
      </div>
      <div className="min-w-0">
        <GamesPerDay values={totals.games_per_day} />
        <div className="text-muted-foreground mt-1 flex justify-between text-[11px]">
          <span>{totals.games_per_day.length} days ago</span>
          <span>today</span>
        </div>
      </div>
      <dl
        className={cn(
          "grid gap-x-6 gap-y-3",
          positions === undefined ? "grid-cols-3" : "grid-cols-2 lg:grid-cols-4",
        )}
      >
        {minor.map(([label, value]) => (
          <div key={label}>
            <dt className={statLabel}>{label}</dt>
            <dd className="text-lg leading-tight font-medium tabular-nums">{count(value)}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

const LAST_WEEK = 7;
const DAY_MS = 24 * 60 * 60 * 1000;

/** A bar per day, oldest first and ending today (UTC); the last 7 days, which the "Last 7
 * days" total counts, are darker. */
function GamesPerDay({ values }: { values: number[] }) {
  const max = Math.max(...values, 1);
  const today = Date.now();
  return (
    <div
      className="flex h-14 w-full items-end gap-px"
      role="img"
      aria-label={`Games per day, last ${values.length} days`}
    >
      {values.map((value, i) => {
        const daysAgo = values.length - 1 - i;
        const day = new Date(today - daysAgo * DAY_MS).toISOString().slice(0, 10);
        return (
          // The full-height column carries the tooltip, so a day without games has one.
          <div
            key={day}
            className="flex h-full flex-1 items-end"
            title={`${day}: ${count(value)} games`}
          >
            <div
              className={cn(
                "w-full rounded-t-sm",
                daysAgo < LAST_WEEK ? "bg-progress" : "bg-progress/45",
              )}
              // A day with any games keeps a sliver of a bar.
              style={{ height: `${Math.max((value / max) * 100, value > 0 ? 2 : 0)}%` }}
            />
          </div>
        );
      })}
    </div>
  );
}
