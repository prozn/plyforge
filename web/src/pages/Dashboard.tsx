import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import {
  Activity,
  Cpu,
  FlaskConical,
  LayoutList,
  type LucideIcon,
  Rows3,
  Server,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { useLiveTests } from "@/api/events";
import {
  getListTestsQueryKey,
  listTests,
  useGetInstanceTotals,
  useListTests,
} from "@/api/generated";
import {
  type ListTestsParams,
  type Test,
  type TestPage,
  TestType,
  type VerdictFilter,
} from "@/api/generated/model";
import { API_PAGE_LIMIT, readAll } from "@/api/pages";
import { Button, buttonVariants } from "@/components/ui/button";
import { inlineLink, itemLink } from "@/components/ui/link";
import { NativeSelect } from "@/components/ui/native-select";
import { count } from "@/lib/format";
import { useStoredChoice, useStoredToggle } from "@/lib/useStoredChoice";
import { cn } from "@/lib/utils";
import {
  ComparisonCell,
  EloCell,
  EndedAtCell,
  EndedCell,
  PlannedCell,
  ProgressCell,
  RowActions,
  TestCell,
  TypeCell,
} from "./dashboardCells";
import { totalsTiles } from "./dashboardLabels";
import { PageHeader } from "./Field";
import { Pager } from "./Pager";
import { RunningPanels } from "./RunningPanels";
import { formatDuration, TEST_TYPE_LABELS, VERDICT_LABELS } from "./testLabels";
import { useEngines } from "./useEngines";
import { useUsers } from "./useUsers";

const route = getRouteApi("/_app");

// Running, paused and queued tests are shown in full, read a page at a time.
const ACTIVE: ListTestsParams = { state: ["running", "paused", "pending"] };
const ENDED_PAGE = 25;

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

/** How the Running section shows its tests: a live panel each, or table rows. */
const RUNNING_VIEWS = ["panels", "table"] as const;
type RunningView = (typeof RUNNING_VIEWS)[number];
// One key for everyone on this browser, so the choice holds in the Public view too.
const RUNNING_VIEW_KEY = "plyforge.dashboard.running";

/**
 * The tests dashboard: the instance's totals, then running tests to watch, paused and
 * queued ones, and ended ones to review, live.
 */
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
  const ended = useEndedTests();
  const [runningView, setRunningView] = useStoredChoice(RUNNING_VIEW_KEY, RUNNING_VIEWS, "panels");
  if (!active.data || !ended.page) return null;

  const tests = active.data.items;
  if (tests.length === 0 && ended.page.total === 0 && !ended.filtered) {
    return (
      <>
        <WebhooksWarning />
        <NoTests />
      </>
    );
  }
  // Oldest first, the order the scheduler hands them out in.
  const byAge = (a: Test, b: Test) => a.id - b.id;
  const running = tests.filter((t) => t.state === "running").sort(byAge);
  const paused = tests.filter((t) => t.state === "paused").sort(byAge);
  const queued = tests.filter((t) => t.state === "pending").sort(byAge);

  return (
    <>
      <PageHeader title="Tests">
        {me && (
          <Link to="/tests/new" className={buttonVariants({ size: "sm" })}>
            New test
          </Link>
        )}
      </PageHeader>
      <WebhooksWarning />
      <Totals counts={{ running: running.length, paused: paused.length, queued: queued.length }} />
      <div className="mt-7 space-y-7">
        {running.length > 0 && (
          <Section
            title="Running"
            count={running.length}
            dot="bg-positive"
            controls={<RunningViewSwitch view={runningView} onView={setRunningView} />}
          >
            {runningView === "table" ? (
              <>
                {/* Phones always get panels. */}
                <div className="max-sm:hidden">
                  <TestTable tests={running} columns={RUNNING} />
                </div>
                <div className="sm:hidden">
                  <RunningPanels tests={running} />
                </div>
              </>
            ) : (
              <RunningPanels tests={running} />
            )}
          </Section>
        )}
        {paused.length > 0 && (
          <Section title="Paused" count={paused.length} dot="bg-warning">
            <TestTable tests={paused} columns={PAUSED} />
          </Section>
        )}
        {queued.length > 0 && (
          <Section title="Queued" count={queued.length} dot="bg-subtle">
            <TestTable tests={queued} columns={QUEUED} />
          </Section>
        )}
        <Section title="Ended" count={ended.page.total} controls={<EndedFilters ended={ended} />}>
          {ended.page.items.length === 0 ? (
            <p className="text-muted-foreground rounded-lg border border-dashed py-6 text-center text-sm">
              No ended tests match.
            </p>
          ) : (
            <TestTable tests={ended.page.items} columns={ENDED} />
          )}
          <Pager
            page={{ total: ended.page.total, offset: ended.offset }}
            size={ENDED_PAGE}
            onOffset={ended.setOffset}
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

/** Four compact tiles in one bordered strip; two by two on narrow screens. */
function Totals({ counts }: { counts: { running: number; paused: number; queued: number } }) {
  const totals = useGetInstanceTotals({ query: { refetchInterval: 60_000 } }).data;
  if (!totals) return null;
  const tiles = totalsTiles(totals, counts);
  return (
    <dl
      className="bg-border grid grid-cols-2 gap-px overflow-hidden rounded-lg border md:grid-cols-4"
      data-testid="instance-totals"
    >
      <Tile
        icon={Server}
        label={
          <Link to="/workers" className={itemLink}>
            Workers
          </Link>
        }
        value={tiles.workers.value}
        of={tiles.workers.of}
      >
        {tiles.workers.context}
      </Tile>
      <Tile icon={Cpu} label="Threads busy" value={tiles.threads.value} of={tiles.threads.of}>
        <span className="tabular-nums">{tiles.threads.context}</span>
        {tiles.threads.utilisation !== null && (
          <span className="bg-progress-track h-1 max-w-24 flex-1 overflow-hidden rounded-full">
            <span
              className="bg-progress block h-full"
              style={{ width: `${tiles.threads.utilisation * 100}%` }}
            />
          </span>
        )}
      </Tile>
      <Tile icon={Activity} label="Games / min" value={tiles.games.value}>
        {tiles.games.context}
      </Tile>
      <Tile icon={FlaskConical} label="Active tests" value={tiles.tests.value}>
        {tiles.tests.context}
      </Tile>
    </dl>
  );
}

function Tile({
  icon: Icon,
  label,
  value,
  of,
  children,
}: {
  icon: LucideIcon;
  label: ReactNode;
  value: string;
  of?: string;
  children: ReactNode;
}) {
  return (
    <div className="bg-card min-w-0 px-4 py-3">
      <dt className="text-muted-foreground flex items-center gap-1.5 text-xs font-medium">
        <Icon className="text-subtle size-3.5" strokeWidth={1.75} aria-hidden="true" />
        {label}
      </dt>
      <dd className="mt-0.5 text-[26px] leading-tight font-semibold tracking-tight tabular-nums sm:text-[28px]">
        {value}
        {of && (
          <span className="text-muted-foreground ml-1 text-sm font-medium tracking-normal">
            {of}
          </span>
        )}
      </dd>
      <dd className="text-muted-foreground mt-0.5 flex items-center gap-2 truncate text-xs">
        {children}
      </dd>
    </div>
  );
}

function Section({
  title,
  count,
  dot,
  controls,
  children,
}: {
  title: string;
  count: number;
  dot?: string;
  controls?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-label={title}>
      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-2">
        <h2 className="flex items-center gap-2 text-[15px] font-semibold">
          {dot && <span className={cn("size-2 rounded-full", dot)} aria-hidden="true" />}
          {title}
          <span className="text-muted-foreground text-[13px] font-medium tabular-nums">
            {count}
          </span>
        </h2>
        {controls && <div className="flex flex-wrap items-center gap-2 sm:ml-auto">{controls}</div>}
      </div>
      {children}
    </section>
  );
}

/** Panels or rows for the Running section; hidden on phones, which always get panels. */
function RunningViewSwitch({
  view,
  onView,
}: {
  view: RunningView;
  onView: (view: RunningView) => void;
}) {
  const options: [RunningView, LucideIcon, string][] = [
    ["panels", LayoutList, "Panels"],
    ["table", Rows3, "Rows"],
  ];
  return (
    <fieldset
      className="bg-card inline-flex rounded-md border p-0.5 max-sm:hidden"
      aria-label="Show running tests as"
    >
      {options.map(([value, Icon, label]) => (
        <button
          key={value}
          type="button"
          title={label}
          aria-label={label}
          aria-pressed={view === value}
          onClick={() => onView(value)}
          className={cn(
            "text-muted-foreground hover:text-foreground rounded-sm p-1",
            view === value && "bg-muted text-foreground",
          )}
        >
          <Icon className="size-4" strokeWidth={1.75} aria-hidden="true" />
        </button>
      ))}
    </fieldset>
  );
}

/** Where a cell goes in a phone's stacked row; cells without one are left out there. */
type Area = "id" | "cmp" | "elo" | "type" | "sub";

type Column = {
  heading: string;
  /** The column's width from `sm` up; the one without takes what's left. */
  width?: string;
  right?: boolean;
  area?: Area;
  cell: (test: Test) => ReactNode;
};

const AREAS: Record<Area, string> = {
  id: "max-sm:[grid-area:id]",
  cmp: "max-sm:[grid-area:cmp]",
  elo: "max-sm:[grid-area:elo] max-sm:text-right",
  type: "max-sm:[grid-area:type]",
  sub: "max-sm:[grid-area:sub]",
};

const TEST: Column = {
  heading: "Test",
  width: "w-37",
  area: "id",
  cell: (t) => <TestCell test={t} />,
};
const COMPARISON: Column = {
  heading: "Comparison",
  area: "cmp",
  cell: (t) => <ComparisonCell test={t} />,
};
const TYPE: Column = {
  heading: "Type · TC",
  width: "w-32",
  area: "type",
  cell: (t) => <TypeCell test={t} />,
};
const PROGRESS: Column = {
  heading: "Progress",
  width: "w-56",
  area: "sub",
  cell: (t) => <ProgressCell test={t} />,
};
const ELO: Column = {
  heading: "Elo (95%)",
  width: "w-32",
  right: true,
  area: "elo",
  cell: (t) => <EloCell test={t} />,
};
const ACTIONS: Column = { heading: "", width: "w-10", cell: (t) => <RowActions test={t} /> };

const RUNNING: Column[] = [
  TEST,
  COMPARISON,
  TYPE,
  PROGRESS,
  ELO,
  {
    heading: "ETA",
    width: "w-20",
    right: true,
    cell: (t) => <span className="tabular-nums">{formatDuration(t.eta_seconds)}</span>,
  },
  {
    heading: "Workers",
    width: "w-18",
    right: true,
    cell: (t) => <span className="tabular-nums">{t.workers}</span>,
  },
  ACTIONS,
];
const PAUSED: Column[] = [TEST, COMPARISON, TYPE, PROGRESS, ELO, ACTIONS];
const QUEUED: Column[] = [
  TEST,
  COMPARISON,
  TYPE,
  { heading: "Planned", width: "w-56", area: "sub", cell: (t) => <PlannedCell test={t} /> },
  ACTIONS,
];
const ENDED: Column[] = [
  TEST,
  COMPARISON,
  TYPE,
  { heading: "Ended", width: "w-36", area: "sub", cell: (t) => <EndedCell test={t} /> },
  ELO,
  {
    heading: "Games",
    width: "w-24",
    right: true,
    cell: (t) =>
      t.type === "spsa" ? (
        <span className="whitespace-nowrap">
          <span className="tabular-nums">{count(t.spsa_progress?.iterations ?? 0)}</span>{" "}
          <span className="text-muted-foreground text-xs">iter</span>
        </span>
      ) : (
        <span className="tabular-nums">{count(t.results.games)}</span>
      ),
  },
  { heading: "Ended at", width: "w-24", right: true, cell: (t) => <EndedAtCell test={t} /> },
  ACTIONS,
];

/**
 * A section's tests as rows of its own columns. From `sm` up the columns have fixed
 * widths, so the sections line up, and a screen too narrow for them scrolls the box;
 * on phones each row stacks into three lines instead.
 */
function TestTable({ tests, columns }: { tests: Test[]; columns: Column[] }) {
  return (
    <div className="bg-card overflow-hidden rounded-lg border" data-testid="tests-table">
      <div className="sm:overflow-x-auto">
        <table className="w-full table-fixed text-sm max-sm:block sm:min-w-[56rem]">
          <thead className="text-muted-foreground text-left text-xs max-sm:hidden">
            <tr className="border-b">
              {columns.map((column, i) => (
                <th
                  // Headings repeat as blanks, so the position keys them.
                  // biome-ignore lint/suspicious/noArrayIndexKey: columns never reorder
                  key={i}
                  className={cn(
                    "px-3 py-2 font-medium whitespace-nowrap",
                    column.width,
                    column.right && "text-right",
                  )}
                >
                  {column.heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="max-sm:block">
            {tests.map((test) => (
              <tr
                key={test.id}
                className={cn(
                  "group hover:bg-muted border-t first:border-t-0",
                  // Phones: `#id` down the left; comparison and Elo, then type and TC,
                  // then progress, Planned or how it ended.
                  "max-sm:grid max-sm:grid-cols-[auto_minmax(0,1fr)_auto] max-sm:gap-x-3 max-sm:gap-y-1.5 max-sm:px-3 max-sm:py-2.5",
                  "max-sm:[grid-template-areas:'id_cmp_elo'_'id_type_type'_'id_sub_sub']",
                )}
              >
                {columns.map((column, i) => (
                  <td
                    // biome-ignore lint/suspicious/noArrayIndexKey: columns never reorder
                    key={i}
                    className={cn(
                      "h-13 px-3 py-2 align-middle max-sm:h-auto max-sm:p-0",
                      column.right && "text-right",
                      column.area
                        ? cn("max-sm:block max-sm:min-w-0", AREAS[column.area])
                        : "max-sm:hidden",
                    )}
                  >
                    {column.cell(test)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

type EndedFilter = {
  engine: string;
  author: string;
  type: TestType | "";
  verdict: VerdictFilter | "";
};

/** A page of ended tests, filtered as the viewer chose. "Mine" is kept per browser. */
function useEndedTests() {
  const { me } = route.useRouteContext();
  const [filter, setFilterState] = useState<EndedFilter>({
    engine: "",
    author: "",
    type: "",
    verdict: "",
  });
  const username = me?.username;
  const [mine, setMineState] = useStoredToggle(
    username === undefined ? undefined : mineKey(username),
  );
  const [offset, setOffset] = useState(0);
  const author = mine && username ? username : filter.author;
  const query = useListTests(
    {
      // Cancelled tests ended too, without a verdict.
      state: ["finished", "cancelled"],
      limit: ENDED_PAGE,
      offset,
      // Left out when unset: the client would send null as the text "null".
      engine: filter.engine || undefined,
      author: author || undefined,
      type: filter.type ? [filter.type] : undefined,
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
    filtered: Boolean(filter.engine || author || filter.type || filter.verdict),
    setFilter(change: Partial<EndedFilter>) {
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

type Ended = ReturnType<typeof useEndedTests>;

const VERDICTS: [VerdictFilter | "", string][] = [
  ["", "Any verdict"],
  ["passed", VERDICT_LABELS.passed],
  ["failed", VERDICT_LABELS.failed],
  ["none", "No verdict"],
];

const TYPES: [TestType | "", string][] = [
  ["", "Any type"],
  ...Object.values(TestType).map((type): [TestType, string] => [type, TEST_TYPE_LABELS[type]]),
];

// A filter that is set stands out, as "Mine" does when on.
const SET_FILTER = "border-brand bg-brand-soft";

function EndedFilters({ ended }: { ended: Ended }) {
  const { me } = route.useRouteContext();
  const engines = useEngines();
  const users = useUsers();
  const { filter, mine, setFilter, setMine } = ended;
  const select = "h-8 w-auto max-w-48 md:text-[13px]";
  return (
    <>
      <NativeSelect
        aria-label="Engine"
        className={cn(select, filter.engine && SET_FILTER)}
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
        className={cn(select, !mine && filter.author && SET_FILTER)}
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
        aria-label="Type"
        className={cn(select, filter.type && SET_FILTER)}
        value={filter.type}
        onChange={(event) => {
          const type = TYPES.find(([value]) => value === event.target.value);
          setFilter({ type: type?.[0] ?? "" });
        }}
      >
        {TYPES.map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </NativeSelect>
      <NativeSelect
        aria-label="Verdict"
        className={cn(select, filter.verdict && SET_FILTER)}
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
          aria-pressed={mine}
          className={cn(mine && cn(SET_FILTER, "text-brand-tint hover:bg-brand-soft"))}
          onClick={() => setMine(!mine)}
        >
          Mine
        </Button>
      )}
    </>
  );
}
