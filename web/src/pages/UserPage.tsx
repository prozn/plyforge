import { getRouteApi, Link } from "@tanstack/react-router";
import { ApiProblem } from "@/api/fetcher";
import { useGetUser, useListTests } from "@/api/generated";
import type { UserProfile } from "@/api/generated/model";
import { inlineLink, itemLink } from "@/components/ui/link";
import { Panel } from "@/components/ui/panel";
import { count, dayLabel } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Badge } from "./Badge";
import { ContributionTotals } from "./ContributionTotals";
import { ComparisonCell, EloCell } from "./dashboardCells";
import { engineDetailsPath, SETTINGS_SECTIONS } from "./settingsSections";
import { StateBadge } from "./TestReport";
import { atLeast, ROLE_LABELS } from "./userLabels";
import { sinceLabel, testName, WorkerStateBadge } from "./Workers";

const route = getRouteApi("/_app/users/$username");
const appRoute = getRouteApi("/_app");

const RECENT_TESTS = 10;

/** A member's public page: their contribution, with a bar for each of the last 30 days
 * and per worker token too, their workers, recent tests and the Engines they own. Tokens
 * show only by label. */
export function UserPage() {
  const { username } = route.useParams();
  const { me } = appRoute.useRouteContext();
  const query = useGetUser(username, { query: { refetchInterval: 60_000 } });
  if (query.error instanceof ApiProblem && query.error.status === 404) {
    return (
      <section className="py-16 text-center">
        <h1 className="text-2xl font-semibold tracking-tight">No such member</h1>
        <Link to="/leaderboard" className={cn(inlineLink, "mt-2 inline-block text-sm")}>
          Leaderboard
        </Link>
      </section>
    );
  }
  const user = query.data;
  if (!user) return null;
  return (
    <div className="space-y-4">
      <Link to="/leaderboard" className="text-muted-foreground hover:text-foreground text-sm">
        ← Leaderboard
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">{user.username}</h1>
        <Badge>{ROLE_LABELS[user.role]}</Badge>
        {user.status === "deactivated" && <Badge>Deactivated</Badge>}
        <span className="text-muted-foreground text-sm">Joined {dayLabel(user.joined_at)}</span>
        {me && atLeast(me.role, "admin") && (
          <Link
            to={SETTINGS_SECTIONS.users.to}
            className={cn(itemLink, "ml-auto text-sm font-medium")}
          >
            Manage in Settings
          </Link>
        )}
      </div>
      <ContributionTotals totals={user} />
      <Panel
        title={
          <>
            Workers{" "}
            <span className="text-muted-foreground font-normal">
              · {count(user.active_workers)} active of {count(user.workers.length)}
            </span>
          </>
        }
      >
        <Workers user={user} showTokens={me !== null} />
      </Panel>
      {me && (
        <Panel title="Contribution by worker token">
          <Tokens user={user} />
        </Panel>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Recent tests" hint={`The newest ${RECENT_TESTS}`}>
          <RecentTests username={user.username} />
        </Panel>
        <Panel title={`Engines owned (${user.owned_engines.length})`}>
          <Engines user={user} />
        </Panel>
      </div>
    </div>
  );
}

function EmptyState({ children }: { children: string }) {
  return <p className="text-muted-foreground text-sm">{children}</p>;
}

function Tokens({ user }: { user: UserProfile }) {
  if (user.tokens.length === 0) return <EmptyState>No worker tokens.</EmptyState>;
  const number = "px-2 py-1 text-right tabular-nums";
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="text-muted-foreground text-left text-xs">
          <tr>
            <th className="px-2 py-1 font-medium">Token</th>
            <th className="px-2 py-1 text-right font-medium">Workers</th>
            <th className="px-2 py-1 text-right font-medium">Games</th>
            <th className="px-2 py-1 text-right font-medium">CPU-hours</th>
          </tr>
        </thead>
        <tbody>
          {user.tokens.map((token) => (
            <tr key={token.id} className="border-t">
              <td className="px-2 py-1">{token.label}</td>
              <td className={number}>{count(token.workers)}</td>
              <td className={number}>{count(token.games)}</td>
              <td className={number}>{count(Math.round(token.cpu_hours))}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Workers({ user, showTokens }: { user: UserProfile; showTokens: boolean }) {
  if (user.workers.length === 0) return <EmptyState>No worker has connected yet.</EmptyState>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[40rem] text-sm">
        <thead className="text-muted-foreground text-left text-xs">
          <tr>
            <th className="px-2 py-1 font-medium">Worker</th>
            <th className="px-2 py-1 font-medium">State</th>
            {showTokens && <th className="px-2 py-1 font-medium">Token</th>}
            <th className="px-2 py-1 font-medium">CPU</th>
            <th className="px-2 py-1 text-right font-medium">Games 7d</th>
            <th className="px-2 py-1 font-medium">Last seen</th>
          </tr>
        </thead>
        <tbody>
          {user.workers.map((worker) => (
            <tr key={worker.id} className="border-t align-top">
              <td className="px-2 py-1">
                <Link
                  to="/workers/$workerId"
                  params={{ workerId: worker.id }}
                  className={cn(itemLink, "font-medium")}
                >
                  {worker.name}
                </Link>
              </td>
              <td className="px-2 py-1">
                <WorkerStateBadge state={worker.state} />
                {worker.current_test && (
                  <Link
                    to="/tests/$testId"
                    params={{ testId: worker.current_test.id }}
                    className={cn(itemLink, "ml-2 font-medium")}
                  >
                    {testName(worker.current_test)}
                  </Link>
                )}
              </td>
              {showTokens && <td className="px-2 py-1">{worker.token_label}</td>}
              <td className="max-w-56 truncate px-2 py-1">{worker.cpu ?? "Unknown CPU"}</td>
              <td className="px-2 py-1 text-right tabular-nums">{count(worker.games_7d)}</td>
              <td className="text-muted-foreground px-2 py-1 whitespace-nowrap">
                {sinceLabel(worker.last_seen_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RecentTests({ username }: { username: string }) {
  const tests = useListTests(
    { author: username, limit: RECENT_TESTS },
    { query: { refetchInterval: 60_000 } },
  ).data;
  if (!tests) return null;
  if (tests.items.length === 0) return <EmptyState>No tests yet.</EmptyState>;
  return (
    <ul className="divide-y text-sm">
      {tests.items.map((test) => (
        <li
          key={test.id}
          className="grid grid-cols-[2.5rem_minmax(0,1fr)_auto] items-center gap-3 py-2 sm:grid-cols-[2.5rem_minmax(0,1fr)_auto_5.5rem_6rem]"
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
            <span className="text-muted-foreground max-w-[40%] shrink-0 truncate text-xs">
              {test.engine}
            </span>
            <ComparisonCell test={test} inline />
          </Link>
          <span className="justify-self-end">
            <StateBadge test={test} />
          </span>
          <span className="max-sm:hidden">
            <EloCell test={test} />
          </span>
          <span className="text-right text-xs whitespace-nowrap tabular-nums max-sm:hidden">
            {count(test.results.games)} games
          </span>
        </li>
      ))}
    </ul>
  );
}

function Engines({ user }: { user: UserProfile }) {
  const { me } = appRoute.useRouteContext();
  if (user.owned_engines.length === 0) return <EmptyState>Owns no Engines.</EmptyState>;
  return (
    <ul className="divide-y text-sm">
      {user.owned_engines.map((engine) => (
        <li key={engine.slug} className="flex items-center gap-2 py-1.5">
          <Link
            to={engineDetailsPath(me !== null)}
            params={{ slug: engine.slug }}
            className={cn(itemLink, "min-w-0 truncate font-medium")}
            title={engine.name}
          >
            {engine.name}
          </Link>
          {engine.archived && <Badge>Archived</Badge>}
        </li>
      ))}
    </ul>
  );
}
