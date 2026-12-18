// The Recent tests rows on the user and Engine pages.
import { Link } from "@tanstack/react-router";
import type { Test } from "@/api/generated/model";
import { itemLink } from "@/components/ui/link";
import { count } from "@/lib/format";
import { cn } from "@/lib/utils";
import { ComparisonCell } from "./dashboardCells";
import { StateBadge } from "./TestReport";

/** Each test as its number, what it compares, its state and the games played; with its
 * Engine first unless the page is the Engine's own. */
export function RecentTestList({
  tests,
  showEngine,
}: {
  tests: readonly Test[];
  showEngine: boolean;
}) {
  if (tests.length === 0) return <p className="text-muted-foreground text-sm">No tests yet.</p>;
  return (
    <ul className="divide-y text-sm">
      {tests.map((test) => (
        <li
          key={test.id}
          className="grid grid-cols-[2.5rem_minmax(0,1fr)_auto] items-center gap-3 py-2 sm:grid-cols-[2.5rem_minmax(0,1fr)_auto_6rem]"
        >
          <Link
            to="/tests/$testId"
            params={{ testId: test.id }}
            className={cn(itemLink, "font-mono text-xs font-medium")}
          >
            #{test.id}
          </Link>
          <Link
            to="/tests/$testId"
            params={{ testId: test.id }}
            className="flex min-w-0 items-baseline gap-2"
          >
            {showEngine && (
              <span className="text-muted-foreground max-w-[40%] shrink-0 truncate text-xs">
                {test.engine}
              </span>
            )}
            <ComparisonCell test={test} inline />
          </Link>
          <span className="justify-self-end">
            <StateBadge test={test} />
          </span>
          <span className="text-right text-xs whitespace-nowrap tabular-nums max-sm:hidden">
            {count(test.results.games)} games
          </span>
        </li>
      ))}
    </ul>
  );
}
