import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { type ReactNode, useEffect, useState } from "react";
import { useLiveTests } from "@/api/events";
import {
  getListTestsQueryKey,
  listTests,
  useGetInstanceTotals,
  useListTests,
} from "@/api/generated";
import type { ListTestsParams, Test, TestPage, VerdictFilter } from "@/api/generated/model";
import { API_PAGE_LIMIT, readAll } from "@/api/pages";
import { Button, buttonVariants } from "@/components/ui/button";
import { inlineLink, itemLink } from "@/components/ui/link";
import { NativeSelect } from "@/components/ui/native-select";
import { cn } from "@/lib/utils";
import { PageHeader, shortSha } from "./Field";
import { Pager } from "./Pager";
import { StateBadge } from "./TestReport";
import {
  eloLabel,
  formatDuration,
  gamesLabel,
  showsProgress,
  TEST_TYPE_LABELS,
} from "./testLabels";
import { useEngines } from "./useEngines";
import { useUsers } from "./useUsers";

const route = getRouteApi("/_app");

// Running, paused and queued tests are shown in full, read a page at a time.
const ACTIVE: ListTestsParams = { state: ["running", "paused", "pending"] };
const FINISHED_PAGE = 25;

/** Every active test, wrapped as a single page so live event patches keep working. */
export async function listAllActiveTests(signal?: AbortSignal): Promise<TestPage> {
  const rows = await readAll((offset) =>
    listTests({ ...ACTIVE, limit: API_PAGE_LIMIT, offset }, { signal }),
  );
  // Offset paging can repeat a row if a test moves between states mid-read.
  const items = [...new Map(rows.map((test) => [test.id, test])).values()];
  return { items, total: items.length, limit: items.length, offset: 0 };
}
/** Where this browser keeps a member's "Mine" toggle. */
const mineKey = (username: string) => `plyforge.dashboard.mine.${username}`;

/** The tests dashboard: the instance's totals, then every test by state, live. */
export function Dashboard() {
  const { me } = route.useRouteContext();
  useLiveTests();
  // Refreshed each minute as well, since a lease running out sends no event but
  // changes a test's workers and ETA.
  const active = useQuery({
    queryKey: [...getListTestsQueryKey(ACTIVE), "all"],
    queryFn: ({ signal }) => listAllActiveTests(signal),
    refetchInterval: 60_000,
  });
  const finished = useFinishedTests();
  if (!active.data || !finished.page) return null;

  const tests = active.data.items;
  if (tests.length === 0 && finished.page.total === 0 && !finished.filtered) {
    return (
      <>
        <WebhooksWarning />
        <NoTests />
      </>
    );
  }
  // Oldest first, the order the scheduler hands them out in.
  const byAge = (a: Test, b: Test) => a.id - b.id;
  const sections: [string, Test[]][] = [
    ["Running", tests.filter((t) => t.state === "running").sort(byAge)],
    ["Paused", tests.filter((t) => t.state === "paused").sort(byAge)],
    ["Queued", tests.filter((t) => t.state === "pending").sort(byAge)],
  ];

  return (
    <>
      <PageHeader title="Tests">
        {me && (
          <Link to="/tests/new" className={buttonVariants({ size: "sm" })}>
            New test
          </Link>
        )}
      </PageHeader>
      <Totals />
      <div className="mt-6 space-y-8">
        {sections.map(([title, items]) =>
          items.length === 0 ? null : (
            <Section key={title} title={title} count={items.length}>
              <TestTable tests={items} />
            </Section>
          ),
        )}
        <Section
          title="Finished"
          count={finished.page.total}
          controls={<FinishedFilters finished={finished} />}
        >
          {finished.page.items.length === 0 ? (
            <p className="text-muted-foreground py-6 text-center text-sm">
              No finished tests match.
            </p>
          ) : (
            <TestTable tests={finished.page.items} />
          )}
          <Pager
            page={{ total: finished.page.total, offset: finished.offset }}
            size={FINISHED_PAGE}
            onOffset={finished.setOffset}
            newestFirst
          />
        </Section>
      </div>
    </>
  );
}

function NoTests() {
  const { me } = route.useRouteContext();
  return (
    <section className="rounded-lg border border-dashed px-6 py-16 text-center">
      <h1 className="text-2xl font-semibold tracking-tight">No tests yet</h1>
      {me && (
        <>
          <p className="text-muted-foreground mt-1 text-sm">
            Register an Engine, then create a test and start a worker to play it.
          </p>
          <Link to="/tests/new" className={buttonVariants({ className: "mt-4" })}>
            New test
          </Link>
        </>
      )}
    </section>
  );
}

/** The admin's warning that webhooks were turned off for failing; nothing otherwise. */
function WebhooksWarning() {
  // The same query as the totals strip, so it costs no request of its own.
  const totals = useGetInstanceTotals({ query: { refetchInterval: 60_000 } }).data;
  const failing = totals?.webhooks_auto_disabled ?? 0;
  if (failing === 0) return null;
  return (
    <p
      className="mb-3 rounded-md border border-warning/40 px-3 py-2 text-sm text-warning"
      role="alert"
    >
      {failing === 1 ? "A webhook was" : `${failing} webhooks were`} turned off after a day of
      failed deliveries.{" "}
      <Link to="/settings/webhooks" className={cn(inlineLink, "font-medium")}>
        Check webhooks
      </Link>
    </p>
  );
}

function Totals() {
  const totals = useGetInstanceTotals({ query: { refetchInterval: 60_000 } }).data;
  const tiles: [string, string, boolean?][] = totals
    ? [
        ["Workers playing", `${totals.workers_playing} / ${totals.workers_connected}`, true],
        ["Threads busy", String(totals.threads_busy)],
        ["Games / min", totals.games_per_minute.toFixed(1)],
        ["Tests running", String(totals.tests_running)],
      ]
    : [];
  return (
    <>
      <WebhooksWarning />
      <dl className="grid grid-cols-2 gap-3 md:grid-cols-4" data-testid="instance-totals">
        {tiles.map(([label, value, workers]) => (
          <div key={label} className="bg-card rounded-lg border px-4 py-3">
            <dt className="text-muted-foreground text-xs font-medium">
              {workers ? (
                <Link to="/workers" className={itemLink}>
                  {label}
                </Link>
              ) : (
                label
              )}
            </dt>
            <dd className="text-[26px] leading-tight font-semibold tracking-tight tabular-nums">
              {value}
            </dd>
          </div>
        ))}
      </dl>
    </>
  );
}

function Section({
  title,
  count,
  controls,
  children,
}: {
  title: string;
  count: number;
  controls?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-label={title}>
      <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-2">
        <h2 className="text-[15px] font-semibold">
          {title}{" "}
          <span className="text-muted-foreground text-[13px] font-medium tabular-nums">
            {count}
          </span>
        </h2>
        {controls}
      </div>
      {children}
    </section>
  );
}

const HEADINGS = [
  ["#", "w-12"],
  ["State", "w-28"],
  ["Engine", "w-24"],
  // Takes the width the others leave: at least 12rem, from the table's min-width.
  ["Dev vs Base", ""],
  ["Type · TC", "w-28"],
  ["Progress", "w-28"],
  ["Trend", "w-28"],
  ["Elo (95%)", "w-36 text-right"],
  ["Games", "w-24 text-right"],
  ["ETA", "w-16 text-right"],
  ["Workers", "w-16 text-right"],
  ["Author", "w-24 pl-4"],
] as const;

/**
 * Tests as dense rows. The columns have fixed widths, so every section lines up, and
 * a screen narrower than the table scrolls it sideways inside its own box.
 */
function TestTable({ tests }: { tests: Test[] }) {
  return (
    <div className="overflow-x-auto" data-testid="tests-table">
      {/* The fixed columns take 66rem, leaving Dev vs Base at least 12rem. */}
      <table className="w-full min-w-[78rem] table-fixed text-sm">
        <thead className="text-muted-foreground text-left text-xs">
          <tr>
            {HEADINGS.map(([heading, width]) => (
              <th key={heading} className={cn("py-1 font-normal", width)}>
                {heading}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {tests.map((test) => (
            <TestRow key={test.id} test={test} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TestRow({ test }: { test: Test }) {
  const showProgress = showsProgress(test);
  const games = gamesLabel(test);
  const sides = `${test.dev.ref} (${shortSha(test.dev.sha)}) vs ${test.base.ref} (${shortSha(test.base.sha)})`;
  return (
    <tr className="hover:bg-muted/50 border-t">
      <td className="py-1.5">
        <Link
          to="/tests/$testId"
          params={{ testId: test.id }}
          className={cn(itemLink, "font-medium")}
        >
          #{test.id}
        </Link>
      </td>
      <td>
        {/* Problem badges (Blocks, build failures) go beside the state. */}
        <div className="flex gap-1">
          <StateBadge test={test} />
        </div>
      </td>
      <td className="truncate">{test.engine}</td>
      <td className="pr-3 font-mono text-xs" title={sides}>
        <div className="text-brand-tint truncate font-medium">{test.dev.ref}</div>
        <div className="text-muted-foreground truncate">vs {test.base.ref}</div>
      </td>
      <td className="text-muted-foreground text-xs">
        <div className="truncate">
          {TEST_TYPE_LABELS[test.type]}
          {test.sprt && ` [${test.sprt.elo0}, ${test.sprt.elo1}]`}
        </div>
        <div className="truncate">{test.tc}</div>
      </td>
      <td className="pr-3">{showProgress && <Progress test={test} />}</td>
      <td>{showProgress && <Trend test={test} />}</td>
      <td className="text-right tabular-nums">{eloLabel(test)}</td>
      <td className="text-right whitespace-nowrap tabular-nums">
        <div>{games.played}</div>
        {games.total && <div className="text-muted-foreground text-xs">{games.total}</div>}
      </td>
      <td className="text-right tabular-nums">{formatDuration(test.eta_seconds)}</td>
      <td className="text-right tabular-nums">{test.state === "running" ? test.workers : ""}</td>
      <td className="text-muted-foreground truncate pl-4">{test.author}</td>
    </tr>
  );
}

/** An SPRT's LLR between its bounds, or the share of a test's games played. */
function Progress({ test }: { test: Test }) {
  const { sprt } = test;
  if (sprt) {
    const llr = test.stats?.sprt?.llr ?? 0;
    return (
      <div title={`LLR ${llr.toFixed(2)} (${sprt.lower.toFixed(2)}, ${sprt.upper.toFixed(2)})`}>
        <LlrBar llr={llr} lower={sprt.lower} upper={sprt.upper} />
        <div className="text-muted-foreground mt-0.5 text-[10px] tabular-nums">
          LLR {llr.toFixed(2)} ({sprt.lower.toFixed(2)}, {sprt.upper.toFixed(2)})
        </div>
      </div>
    );
  }
  if (test.games === null) return null;
  const fraction = Math.min(1, test.results.games / test.games);
  return (
    <div>
      <div className="bg-progress-track h-2 rounded-full">
        <div className="bg-progress h-full rounded-full" style={{ width: `${fraction * 100}%` }} />
      </div>
      <div className="text-muted-foreground mt-0.5 text-[10px] tabular-nums">
        {Math.floor(fraction * 100)}%
      </div>
    </div>
  );
}

/** A bar from zero to the LLR, between the lower bound (left) and the upper (right). */
function LlrBar({ llr, lower, upper }: { llr: number; lower: number; upper: number }) {
  const at = (value: number) => (Math.min(upper, Math.max(lower, value)) - lower) / (upper - lower);
  const zero = at(0);
  const end = at(llr);
  return (
    <div className="bg-progress-track relative h-2 rounded-full">
      <div className="bg-subtle absolute inset-y-0 w-px" style={{ left: `${zero * 100}%` }} />
      <div
        className={cn("absolute inset-y-0 rounded-full", llr >= 0 ? "bg-positive" : "bg-negative")}
        style={{
          left: `${Math.min(zero, end) * 100}%`,
          width: `${Math.abs(end - zero) * 100}%`,
        }}
      />
    </div>
  );
}

const TREND_WIDTH = 104;
const TREND_HEIGHT = 22;

/** An SPRT's LLR over its history, drawn between its bounds. */
function Trend({ test }: { test: Test }) {
  const { sprt, llr_trend: trend } = test;
  if (!sprt || !trend || trend.length < 2) return null;
  // Clamped to the bounds, so a finished SPRT's last LLR stays inside its row.
  const y = (llr: number) => {
    const clamped = Math.min(sprt.upper, Math.max(sprt.lower, llr));
    return TREND_HEIGHT - ((clamped - sprt.lower) / (sprt.upper - sprt.lower)) * TREND_HEIGHT;
  };
  const points = trend
    .map((llr, i) => `${((i / (trend.length - 1)) * TREND_WIDTH).toFixed(1)},${y(llr).toFixed(1)}`)
    .join(" ");
  const last = trend.at(-1) ?? 0;
  return (
    <svg
      width={TREND_WIDTH}
      height={TREND_HEIGHT}
      className={last >= 0 ? "text-positive" : "text-negative"}
      role="img"
      aria-label="LLR trend"
    >
      <line
        x1={0}
        x2={TREND_WIDTH}
        y1={y(0)}
        y2={y(0)}
        className="stroke-border"
        strokeDasharray="2 2"
      />
      <polyline points={points} fill="none" stroke="currentColor" strokeWidth={1.5} />
    </svg>
  );
}

type FinishedFilter = { engine: string; author: string; verdict: VerdictFilter | "" };

/** A page of finished tests, filtered as the viewer chose. "Mine" is kept per browser. */
function useFinishedTests() {
  const { me } = route.useRouteContext();
  const [filter, setFilterState] = useState<FinishedFilter>({
    engine: "",
    author: "",
    verdict: "",
  });
  const username = me?.username;
  const [mine, setMineState] = useState(() => username !== undefined && readMine(username));
  const [offset, setOffset] = useState(0);
  useEffect(() => {
    if (username === undefined) return;
    try {
      localStorage.setItem(mineKey(username), mine ? "1" : "0");
    } catch {
      // Storage may be blocked; the toggle then lasts until the page is left.
    }
  }, [mine, username]);
  const author = mine && username ? username : filter.author;
  const query = useListTests(
    {
      // Cancelled tests ended too, without a verdict.
      state: ["finished", "cancelled"],
      limit: FINISHED_PAGE,
      offset,
      // Left out when unset: the client would send null as the text "null".
      engine: filter.engine || undefined,
      author: author || undefined,
      verdict: filter.verdict || undefined,
    },
    // The last page stays up while the next loads, so a filter change doesn't blank it.
    { query: { placeholderData: keepPreviousData } },
  );
  return {
    page: query.data,
    filter,
    mine,
    offset,
    filtered: Boolean(filter.engine || author || filter.verdict),
    setFilter(change: Partial<FinishedFilter>) {
      setFilterState((current) => ({ ...current, ...change }));
      setOffset(0);
    },
    setMine(value: boolean) {
      setMineState(value);
      setOffset(0);
    },
    setOffset,
  };
}

type Finished = ReturnType<typeof useFinishedTests>;

function readMine(username: string): boolean {
  try {
    return localStorage.getItem(mineKey(username)) === "1";
  } catch {
    return false;
  }
}

const VERDICTS: [VerdictFilter | "", string][] = [
  ["", "Any verdict"],
  ["passed", "Passed"],
  ["failed", "Failed"],
  ["none", "No verdict"],
];

function FinishedFilters({ finished }: { finished: Finished }) {
  const { me } = route.useRouteContext();
  const engines = useEngines();
  const users = useUsers();
  const { filter, mine, setFilter, setMine } = finished;
  const select = "h-8 w-auto max-w-48 text-sm";
  return (
    <div className="flex flex-wrap items-center gap-2">
      <NativeSelect
        aria-label="Engine"
        className={select}
        value={filter.engine}
        onChange={(event) => setFilter({ engine: event.target.value })}
      >
        <option value="">Any engine</option>
        {engines.map((engine) => (
          <option key={engine.slug} value={engine.slug}>
            {engine.name}
          </option>
        ))}
      </NativeSelect>
      <NativeSelect
        aria-label="Author"
        className={select}
        value={mine ? "" : filter.author}
        disabled={mine}
        onChange={(event) => setFilter({ author: event.target.value })}
      >
        <option value="">Any author</option>
        {users.map((user) => (
          <option key={user.username} value={user.username}>
            {user.username}
          </option>
        ))}
      </NativeSelect>
      <NativeSelect
        aria-label="Verdict"
        className={select}
        value={filter.verdict}
        onChange={(event) => {
          const verdict = VERDICTS.find(([value]) => value === event.target.value);
          setFilter({ verdict: verdict?.[0] ?? "" });
        }}
      >
        {VERDICTS.map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </NativeSelect>
      {me && (
        <Button
          variant="outline"
          size="sm"
          className={cn(
            mine &&
              "border-brand bg-brand-soft text-brand-tint hover:bg-brand-soft hover:text-brand-tint",
          )}
          aria-pressed={mine}
          onClick={() => setMine(!mine)}
        >
          Mine
        </Button>
      )}
    </div>
  );
}
