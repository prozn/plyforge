import { keepPreviousData, useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { type ReactNode, useState } from "react";
import { useLiveTest } from "@/api/events";
import { ApiProblem } from "@/api/fetcher";
import {
  getDownloadTestPgnsUrl,
  getGetTestWorkersQueryKey,
  retryWorker,
  useGetEngine,
  useGetTest,
  useGetTestHistory,
  useGetTestWorkers,
  useListTestAuditEntries,
} from "@/api/generated";
import type {
  SpsaProgress,
  SpsaSettings,
  Test,
  TestWorker,
  TestWorkers,
} from "@/api/generated/model";
import { PrototypeSwitcher } from "@/components/PrototypeSwitcher";
import { Button, buttonVariants } from "@/components/ui/button";
import { inlineLink } from "@/components/ui/link";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { copyText } from "@/lib/clipboard";
import { cn } from "@/lib/utils";
import { AuditTable } from "./AuditEntries";
import { overriddenPaths } from "./defaultsLayers";
import { shortSha } from "./Field";
import { gameEndingRows } from "./gameEndings";
import { Pager } from "./Pager";
import { parameterRows } from "./spsaProgress";
import { TestActions } from "./TestActions";
import { EloChart, LlrChart, PENTANOMIAL_LABELS, PentanomialChart, SpsaChart } from "./TestCharts";
import { mayRetry, pgnsLabel, stateLabel, TEST_TYPE_LABELS } from "./testLabels";
import {
  type FormSettingPath,
  formatParameters,
  reportRows,
  SIDE_SETTING_ROWS,
  SIDE_SETTINGS,
} from "./testSettings";
import { copySummary, eloUnit, statsLines } from "./testSummary";
import { DisabledBadge } from "./Workers";
import { workerStatusLabel } from "./workerLabels";

const route = getRouteApi("/_app/tests/$testId");
const appRoute = getRouteApi("/_app");

const STATE_STYLES: Record<Test["state"], string> = {
  pending: "bg-muted text-muted-foreground",
  running: "bg-positive-soft text-positive",
  paused: "bg-warning-soft text-warning",
  finished: "bg-muted text-foreground",
  cancelled: "bg-muted text-muted-foreground line-through",
};

const VERDICT_STYLES: Record<NonNullable<Test["verdict"]>, string> = {
  passed: "bg-positive-soft text-positive",
  failed: "bg-negative-soft text-negative",
};

/** One test's report. It follows the test's event stream, so it updates in place. */
// PROTOTYPE: the variants the switcher cycles.
const VARIANTS = {
  A: "Current page",
  B: "Refresh + table beside settings",
  C: "Refresh + paired list",
  D: "Refresh + tidy paired list",
};

export function TestReport() {
  const { variant: raw } = route.useSearch();
  const variant = raw && raw in VARIANTS ? raw : "B";
  return (
    <>
      {variant === "A" ? <CurrentReport /> : <RefreshedReport config={variant} />}
      <PrototypeSwitcher variants={VARIANTS} current={variant} />
    </>
  );
}

function CurrentReport() {
  const { testId } = route.useParams();
  const { me } = appRoute.useRouteContext();
  useLiveTest(testId);
  // Refreshed each minute as well, since a lease running out sends no event but
  // changes the ETA.
  const query = useGetTest(testId, { query: { refetchInterval: 60_000 } });
  const history = useGetTestHistory(testId).data;
  const test = query.data;
  if (query.error instanceof ApiProblem && query.error.status === 404) {
    return <Gone testId={testId} />;
  }
  if (!test) return null;

  return (
    <div className="max-w-5xl space-y-5">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-muted-foreground w-full text-sm">
          {test.engine} · #{test.id} · {TEST_TYPE_LABELS[test.type]}
          {test.title && (
            <>
              {" · "}
              {test.dev.ref} vs {test.base.ref}
            </>
          )}
        </span>
        <h1 className="text-2xl font-semibold tracking-tight">
          {test.title || (
            <>
              {test.dev.ref} <span className="text-muted-foreground">vs</span> {test.base.ref}
            </>
          )}
        </h1>
        <StateBadge test={test} />
        {me && Object.keys(test.sources).length > 0 && (
          <Link
            to="/tests/new"
            search={{ clone: test.id }}
            className={cn(buttonVariants({ variant: "outline", size: "sm" }), "ml-auto")}
            title="A new test from this one's Revisions, Preset and Overrides, with today's defaults"
          >
            Clone
          </Link>
        )}
        {test.build_failing && (
          <span
            className="inline-flex items-center rounded-md bg-negative-soft px-2 py-0.5 text-xs font-medium text-negative"
            data-testid="build-failing"
            title="A worker failed to build this test's engines, and none has built them"
          >
            Build failing
          </span>
        )}
        <Pgns test={test} downloadable={me !== null} />
        {me && <TestActions test={test} me={me} />}
        {test.description && (
          <p className="text-muted-foreground w-full text-sm whitespace-pre-wrap">
            {test.description}
          </p>
        )}
      </header>

      <div className="grid gap-4 md:grid-cols-[1fr_300px]">
        <div className="relative min-w-0">
          <CopyButton test={test} />
          <pre
            className="bg-muted h-full rounded-lg border p-4 pr-20 font-mono text-sm leading-6 break-words whitespace-pre-wrap tabular-nums"
            data-testid="test-stats"
          >
            {statsLines(test).join("\n")}
          </pre>
        </div>
        <Panel title="Pentanomial" note={`Pairs by Dev's points: ${PENTANOMIAL_LABELS.join(", ")}`}>
          <PentanomialChart pentanomial={test.results.pentanomial} />
        </Panel>
      </div>

      {test.sprt && (
        <Panel title="LLR" note="By pairs played, between the bounds where the test stops">
          <LlrChart
            points={history?.points ?? []}
            lower={test.sprt.lower}
            upper={test.sprt.upper}
          />
        </Panel>
      )}

      {test.spsa ? (
        <>
          <Panel
            title="Parameters"
            note="(value − start) / c by Iterations played; click a name to show it alone"
          >
            <SpsaChart spsa={test.spsa} samples={history?.samples ?? []} />
          </Panel>
          {test.spsa_progress && (
            <Panel title="Parameter values" note="c is the magnitude of the next Perturbation">
              <ParameterTable spsa={test.spsa} progress={test.spsa_progress} />
            </Panel>
          )}
        </>
      ) : (
        <Panel
          title={test.sprt ? "Elo (median-unbiased)" : "Elo (normal approximation)"}
          note="With its 95% interval, by pairs played"
        >
          <EloChart points={history?.points ?? []} />
        </Panel>
      )}

      <Panel title="Workers" note="Blocked workers first">
        <WorkersTable test={test} />
      </Panel>

      <Panel title="Game endings" note="Every ending counts as a normal result">
        <GameEndingsList test={test} />
      </Panel>

      <Panel title="Configuration">
        <Configuration test={test} />
      </Panel>

      {me && <History testId={test.id} />}
    </div>
  );
}

const HISTORY_PAGE = 25;

/** Who did what to the test, and when. Collapsed until opened, and fetched only then. */
function History({ testId }: { testId: number }) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const page = useListTestAuditEntries(
    testId,
    { limit: HISTORY_PAGE, offset },
    { query: { enabled: open, placeholderData: keepPreviousData } },
  ).data;
  return (
    <details
      className="bg-card group min-w-0 rounded-lg border"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
      data-testid="test-history"
    >
      <summary className="flex cursor-pointer flex-wrap items-baseline gap-x-2 px-3 py-2 select-none group-open:border-b">
        <h2 className="text-sm font-semibold">History</h2>
        <span className="text-muted-foreground text-xs">
          Who did what to this test, newest first
        </span>
      </summary>
      <div className="p-3">
        <AuditTable entries={page?.items ?? []} />
        <Pager page={page} size={HISTORY_PAGE} onOffset={setOffset} newestFirst />
      </div>
    </details>
  );
}

/** A test deleted, perhaps while the page was open, or one that never existed. */
function Gone({ testId }: { testId: number }) {
  return (
    <section className="rounded-lg border border-dashed px-6 py-16 text-center">
      <h1 className="text-2xl font-semibold tracking-tight">Test #{testId} doesn't exist</h1>
      <p className="text-muted-foreground mt-1 text-sm">It may have been deleted.</p>
      <Link to="/" className={cn(inlineLink, "mt-4 inline-block text-sm")}>
        All tests
      </Link>
    </section>
  );
}

/** The download of the games its workers uploaded so far, or that they were deleted. */
function Pgns({ test, downloadable }: { test: Test; downloadable: boolean }) {
  const label = pgnsLabel(test.pgns);
  if (label === null) return null;
  if ("note" in label) {
    return (
      <span
        className="text-muted-foreground text-xs"
        data-testid="pgns-deleted"
        title="The instance's PGN retention settings deleted this test's games; its results stay"
      >
        {label.note}
      </span>
    );
  }
  if (!downloadable) {
    return <span className="text-muted-foreground text-xs">{label.summary}</span>;
  }
  return (
    <a
      href={getDownloadTestPgnsUrl(test.id)}
      download
      className={buttonVariants({ variant: "outline", size: "sm" })}
      data-testid="download-pgns"
    >
      Download {label.summary}
    </a>
  );
}

export function StateBadge({ test }: { test: Test }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs font-medium",
        test.verdict ? VERDICT_STYLES[test.verdict] : STATE_STYLES[test.state],
      )}
      data-testid="test-state"
    >
      {test.state === "running" && (
        <span className="size-1.5 animate-pulse rounded-full bg-positive" />
      )}
      {stateLabel(test)}
    </span>
  );
}

function Panel({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="bg-card min-w-0 rounded-lg border">
      <div className="flex flex-wrap items-baseline gap-x-2 border-b px-3 py-2">
        <h2 className="text-sm font-semibold">{title}</h2>
        {note && <span className="text-muted-foreground text-xs">{note}</span>}
      </div>
      <div className="p-3">{children}</div>
    </section>
  );
}

function dateTime(iso: string): string {
  return new Date(iso).toLocaleString();
}

/** A row of the Configuration. */
interface ConfigRow {
  term: string;
  value: ReactNode;
  testId?: string;
  // The settings it shows, whose sources mark it as an Override or edited.
  paths?: (FormSettingPath | "base.ref")[];
}

/**
 * The test's settings as it was created, each marked where its author overrode it, even
 * with the default's own value, or where it was edited since.
 */
function Configuration({ test }: { test: Test }) {
  const overridden = overriddenPaths(test.type, test.overrides);
  const baseEngine: ConfigRow[] =
    test.base_engine === test.engine ? [] : [{ term: "Base Engine", value: test.base_engine }];
  const rows: ConfigRow[] = [
    { term: "Engine", value: test.engine },
    ...baseEngine,
    {
      term: "Dev",
      value: (
        <span className="font-mono text-[13px]">{`${test.dev.ref} (${shortSha(test.dev.sha)})`}</span>
      ),
      testId: "dev-revision",
    },
    {
      term: "Base",
      value: (
        <span className="font-mono text-[13px]">{`${test.base.ref} (${shortSha(test.base.sha)})`}</span>
      ),
      testId: "base-revision",
      paths: ["base.ref"],
    },
    { term: "Dev bench", value: benchLabel(test.dev.bench) },
    { term: "Base bench", value: benchLabel(test.base.bench) },
    { term: "Preset", value: test.preset ?? "None" },
    ...reportRows(test, "time"),
    { term: "Reference NPS", value: test.reference_nps.toLocaleString() },
    ...reportRows(test, "scaling"),
    ...reportRows(test, "rules"),
    ...reportRows(test, "sides"),
    ...reportRows(test, "scheduling"),
    ...(test.sprt ? sprtRows(test.sprt) : []),
    ...(test.spsa ? spsaRows(test.spsa) : []),
    { term: "Author", value: test.author },
    { term: "Created", value: dateTime(test.created_at) },
    { term: "Finished", value: test.finished_at ? dateTime(test.finished_at) : "–" },
  ];
  return (
    <dl className="grid gap-x-6 text-sm sm:grid-cols-2">
      {rows.map(({ term, value, testId, paths = [] }) => {
        // Base's Revision isn't in the defaults stack's Overrides, but its source says
        // whether the author typed it.
        const isOverride = paths.some((path) =>
          path === "base.ref" ? test.sources[path] === "override" : overridden.has(path),
        );
        const isEdited = paths.some((path) => test.sources[path] === "edited");
        return (
          <div key={term} className="flex items-center gap-3 border-b py-1.5 last:border-b-0">
            <dt className="text-muted-foreground w-28 shrink-0">{term}</dt>
            <dd className="truncate font-mono" data-testid={testId}>
              {value}
            </dd>
            {isOverride && (
              <ConfigTag title="Set by the test's author" testId="override-tag">
                Override
              </ConfigTag>
            )}
            {isEdited && <ConfigTag title="Changed since the test was created">Edited</ConfigTag>}
          </div>
        );
      })}
    </dl>
  );
}

function ConfigTag({
  title,
  testId,
  children,
}: {
  title: string;
  testId?: string;
  children: ReactNode;
}) {
  return (
    <span
      title={title}
      className="ml-auto inline-flex shrink-0 items-center rounded bg-warning-soft font-sans px-1.5 py-px text-[11px] font-medium text-warning ring-1 ring-warning/40"
      data-testid={testId}
    >
      {children}
    </span>
  );
}

function benchLabel(bench: number | null): string {
  return bench === null ? "From the first worker" : bench.toLocaleString();
}

/**
 * The workers that played the test or are Blocked from it, with Retry for a Block for
 * those who may retry.
 */
function WorkersTable({ test }: { test: Test }) {
  const testId = test.id;
  const { me } = appRoute.useRouteContext();
  const owners = useGetEngine(test.engine).data?.owners ?? [];
  const canRetry = me !== null && mayRetry(test, owners, me);
  // Refetched by the test's event stream as the test changes, and each minute as well,
  // since a lease running out sends no event but ends a worker's "Playing" (ADR 0004).
  const workers = useGetTestWorkers(testId, { query: { refetchInterval: 60_000 } }).data?.workers;
  if (!workers) return null;
  if (workers.length === 0) {
    return <p className="text-muted-foreground text-sm">No worker has played this test yet.</p>;
  }
  return (
    <Table data-testid="test-workers">
      <TableHeader>
        <TableRow>
          <TableHead>Worker</TableHead>
          <TableHead>Owner</TableHead>
          <TableHead>CPU</TableHead>
          <TableHead>Compiler</TableHead>
          <TableHead className="text-right">Threads</TableHead>
          <TableHead className="text-right">NPS factor</TableHead>
          <TableHead className="text-right">Pairs</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Last report</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {workers.map((worker) => (
          <WorkerRow key={worker.id} testId={testId} worker={worker} canRetry={canRetry} />
        ))}
      </TableBody>
    </Table>
  );
}

function WorkerRow({
  testId,
  worker,
  canRetry,
}: {
  testId: number;
  worker: TestWorker;
  canRetry: boolean;
}) {
  const queryClient = useQueryClient();
  const { me } = appRoute.useRouteContext();
  const retry = useMutation({
    mutationFn: () => retryWorker(testId, worker.id),
    onSuccess: (table) => {
      queryClient.setQueryData<TestWorkers>(getGetTestWorkersQueryKey(testId), table);
    },
  });
  return (
    <TableRow className={cn(worker.block && "bg-negative/5")}>
      <TableCell className="font-medium">{worker.name}</TableCell>
      <TableCell>{worker.owner}</TableCell>
      <TableCell className="text-muted-foreground max-w-48 truncate text-xs">
        {worker.cpu ?? "–"}
      </TableCell>
      <TableCell className="text-muted-foreground font-mono text-xs whitespace-nowrap">
        {worker.compiler ?? "–"}
      </TableCell>
      <TableCell className="text-right tabular-nums">{worker.threads}</TableCell>
      <TableCell className="text-right tabular-nums">
        {worker.nps_factor === null ? "–" : worker.nps_factor.toFixed(2)}
      </TableCell>
      <TableCell className="text-right tabular-nums">{worker.pairs.toLocaleString()}</TableCell>
      <TableCell>
        <div className="flex items-center gap-2">
          <span className={cn(worker.block && "text-negative")}>{workerStatusLabel(worker)}</span>
          {worker.disabled && <DisabledBadge disabled={worker.disabled} />}
          {me && worker.block?.reason === "build_failed" && (
            <Link
              className={cn(inlineLink, "text-sm whitespace-nowrap")}
              to="/tests/$testId/workers/$workerId/build-log"
              params={{ testId, workerId: worker.id }}
            >
              Build log
            </Link>
          )}
          {worker.block && canRetry && (
            <Button
              variant="outline"
              size="sm"
              disabled={retry.isPending}
              onClick={() => retry.mutate()}
            >
              Retry
            </Button>
          )}
        </div>
      </TableCell>
      <TableCell className="text-muted-foreground text-xs whitespace-nowrap">
        {worker.last_report_at ? dateTime(worker.last_report_at) : "–"}
      </TableCell>
    </TableRow>
  );
}

/** Each SPSA parameter's start, current value, change, bounds and current c. */
function ParameterTable({ spsa, progress }: { spsa: SpsaSettings; progress: SpsaProgress }) {
  return (
    <Table data-testid="spsa-parameter-table">
      <TableHeader>
        <TableRow>
          <TableHead>Parameter</TableHead>
          <TableHead className="text-right">Start</TableHead>
          <TableHead className="text-right">Current</TableHead>
          <TableHead className="text-right">Δ</TableHead>
          <TableHead className="text-right">Min</TableHead>
          <TableHead className="text-right">Max</TableHead>
          <TableHead className="text-right">Current c</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {parameterRows(spsa, progress).map((row) => (
          <TableRow key={row.name}>
            <TableCell className="font-mono">{row.name}</TableCell>
            <TableCell className="text-right font-mono tabular-nums">{row.start}</TableCell>
            <TableCell className="text-right font-mono tabular-nums">{row.current}</TableCell>
            <TableCell className="text-right font-mono tabular-nums">{row.delta}</TableCell>
            <TableCell className="text-right font-mono tabular-nums">{row.min}</TableCell>
            <TableCell className="text-right font-mono tabular-nums">{row.max}</TableCell>
            <TableCell className="text-right font-mono tabular-nums">{row.c}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function GameEndingsList({ test }: { test: Test }) {
  return (
    <dl className="grid gap-x-6 text-sm sm:grid-cols-2" data-testid="game-endings">
      {gameEndingRows(test.endings).map(({ label, count }) => (
        <div key={label} className="flex gap-3 border-b py-1.5 last:border-b-0">
          <dt className="text-muted-foreground w-28 shrink-0">{label}</dt>
          <dd className="font-mono tabular-nums">{count}</dd>
        </div>
      ))}
    </dl>
  );
}

function sprtRows(sprt: NonNullable<Test["sprt"]>): ConfigRow[] {
  return [
    {
      term: "SPRT bounds",
      value: `[${sprt.elo0}, ${sprt.elo1}] ${eloUnit(sprt.model)}`,
      paths: ["elo0", "elo1", "elo_model"],
    },
    { term: "α, β", value: `${sprt.alpha}, ${sprt.beta}`, paths: ["alpha", "beta"] },
  ];
}

/** An SPSA test's schedule as it was fixed at creation. */
function spsaRows(spsa: SpsaSettings): ConfigRow[] {
  return [
    { term: "Iterations", value: spsa.iterations.toLocaleString(), paths: ["iterations"] },
    {
      term: "α, γ",
      value: `${spsa.spsa_alpha}, ${spsa.spsa_gamma}`,
      paths: ["spsa_alpha", "spsa_gamma"],
    },
    {
      term: "A-ratio",
      value: `${spsa.a_ratio} (A = ${spsa.a_offset.toLocaleString()})`,
      paths: ["a_ratio"],
    },
    {
      term: "Pairs per Perturbation",
      value: spsa.pairs_per_perturbation ?? "automatic",
      paths: ["pairs_per_perturbation"],
    },
    {
      term: "Parameters",
      value: (
        <span title={formatParameters(spsa.parameters)}>
          {spsa.parameters.map((p) => p.name).join(", ")}
        </span>
      ),
      testId: "spsa-parameters",
      paths: ["parameters"],
    },
  ];
}

const COPY_FEEDBACK_MS = 2000;
const COPY_LABELS = { idle: "Copy", copied: "Copied", failed: "Copy failed" };

/** Puts the Fishtest-style plain-text summary on the clipboard. */
function CopyButton({ test }: { test: Test }) {
  const [status, setStatus] = useState<keyof typeof COPY_LABELS>("idle");
  const copy = async () => {
    const url = new URL(`/tests/${test.id}`, window.location.origin).href;
    setStatus((await copyText(copySummary(test, url))) ? "copied" : "failed");
    window.setTimeout(() => setStatus("idle"), COPY_FEEDBACK_MS);
  };
  return (
    <Button variant="outline" size="sm" className="absolute top-2 right-2" onClick={copy}>
      {COPY_LABELS[status]}
    </Button>
  );
}

// ---------------------------------------------------------------------------------
// PROTOTYPE: the refreshed page. Full width, LLR and Elo side by side, coloured charts,
// no panel notes, Configuration ahead of Workers and Dev/Base compared side by side.
// ---------------------------------------------------------------------------------

function RefreshedReport({ config }: { config: string }) {
  const { testId } = route.useParams();
  const { me } = appRoute.useRouteContext();
  useLiveTest(testId);
  const query = useGetTest(testId, { query: { refetchInterval: 60_000 } });
  const history = useGetTestHistory(testId).data;
  const test = query.data;
  if (query.error instanceof ApiProblem && query.error.status === 404) {
    return <Gone testId={testId} />;
  }
  if (!test) return null;
  const eloTitle = test.sprt ? "Elo (median-unbiased)" : "Elo (normal approximation)";

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-muted-foreground w-full text-sm">
          {test.engine} · #{test.id} · {TEST_TYPE_LABELS[test.type]}
          {test.title && (
            <>
              {" · "}
              <span className="text-brand-tint">{test.dev.ref}</span> vs {test.base.ref}
            </>
          )}
        </span>
        <h1 className="text-2xl font-semibold tracking-tight">
          {test.title || (
            <>
              <span className="text-brand-tint">{test.dev.ref}</span>{" "}
              <span className="text-muted-foreground">vs</span> {test.base.ref}
            </>
          )}
        </h1>
        <StateBadge test={test} />
        {me && Object.keys(test.sources).length > 0 && (
          <Link
            to="/tests/new"
            search={{ clone: test.id }}
            className={cn(buttonVariants({ variant: "outline", size: "sm" }), "ml-auto")}
            title="A new test from this one's Revisions, Preset and Overrides, with today's defaults"
          >
            Clone
          </Link>
        )}
        {test.build_failing && (
          <span
            className="inline-flex items-center rounded-md bg-negative-soft px-2 py-0.5 text-xs font-medium text-negative"
            data-testid="build-failing"
            title="A worker failed to build this test's engines, and none has built them"
          >
            Build failing
          </span>
        )}
        <Pgns test={test} downloadable={me !== null} />
        {me && <TestActions test={test} me={me} />}
        {test.description && (
          <p className="text-muted-foreground w-full text-sm whitespace-pre-wrap">
            {test.description}
          </p>
        )}
      </header>

      <div className="grid items-start gap-4 md:grid-cols-[1fr_360px]">
        <div className="relative min-w-0">
          <CopyButton test={test} />
          <pre
            className="bg-muted rounded-lg border p-4 pr-20 font-mono text-sm leading-6 break-words whitespace-pre-wrap tabular-nums"
            data-testid="test-stats"
          >
            {statsLines(test).join("\n")}
          </pre>
        </div>
        <HintPanel title="Pentanomial" hint="Pairs by Dev's points">
          <PentanomialChart pentanomial={test.results.pentanomial} diverging />
        </HintPanel>
      </div>

      {test.spsa ? (
        <>
          <HintPanel
            title="Parameters"
            hint="(value − start) / c by Iterations played; click a name to show it alone"
          >
            <SpsaChart spsa={test.spsa} samples={history?.samples ?? []} />
          </HintPanel>
          {test.spsa_progress && (
            <HintPanel title="Parameter values" hint="c is the magnitude of the next Perturbation">
              <ParameterTable spsa={test.spsa} progress={test.spsa_progress} />
            </HintPanel>
          )}
        </>
      ) : (
        <div className={cn("grid gap-4", test.sprt && "lg:grid-cols-2")}>
          {test.sprt && (
            <HintPanel title="LLR" hint="By pairs played, between the bounds where the test stops">
              <LlrChart
                points={history?.points ?? []}
                lower={test.sprt.lower}
                upper={test.sprt.upper}
              />
            </HintPanel>
          )}
          <HintPanel title={eloTitle} hint="With its 95% interval, by pairs played">
            <EloChart points={history?.points ?? []} toned />
          </HintPanel>
        </div>
      )}

      <HintPanel title="Configuration">
        {config === "B" ? (
          <ComparedConfiguration test={test} />
        ) : (
          <PairedConfiguration test={test} tidy={config === "D"} />
        )}
      </HintPanel>

      <HintPanel title="Game endings" hint="Every ending counts as a normal result">
        <GameEndingsList test={test} />
      </HintPanel>

      <HintPanel title="Workers" hint="Blocked workers first">
        <WorkersTable test={test} />
      </HintPanel>

      {me && <History testId={test.id} />}
    </div>
  );
}

/** A panel whose note is a tooltip on its heading rather than a subheading. */
function HintPanel({
  title,
  hint,
  children,
}: {
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <section className="bg-card min-w-0 rounded-lg border">
      <div className="border-b px-3 py-2">
        <h2 className={cn("text-sm font-semibold", hint && "cursor-help")} title={hint}>
          {title}
        </h2>
      </div>
      <div className="p-3">{children}</div>
    </section>
  );
}

type Path = FormSettingPath | "base.ref";
interface Cell {
  value: ReactNode;
  // Compared to tell whether Dev and Base differ.
  key: string;
  paths: Path[];
}
interface SidePair {
  term: string;
  dev: Cell | undefined;
  base: Cell | undefined;
}

function cellMarks(test: Test, paths: Path[]) {
  const overridden = overriddenPaths(test.type, test.overrides);
  return {
    isOverride: paths.some((path) =>
      path === "base.ref" ? test.sources[path] === "override" : overridden.has(path),
    ),
    isEdited: paths.some((path) => test.sources[path] === "edited"),
  };
}

function revisionCell(side: Test["dev"], paths: Path[]): Cell {
  return {
    value: (
      <span className="font-mono text-[13px]">
        {side.ref} <span className="whitespace-nowrap">({shortSha(side.sha)})</span>
      </span>
    ),
    key: side.sha,
    paths,
  };
}

/** Everything that may differ between Dev and Base, as pairs. */
function sidePairs(test: Test): SidePair[] {
  const plain = (value: string, paths: Path[] = []): Cell => ({ value, key: value, paths });
  const pairs: SidePair[] = [
    { term: "Engine", dev: plain(test.engine), base: plain(test.base_engine) },
    {
      term: "Revision",
      dev: revisionCell(test.dev, []),
      base: revisionCell(test.base, ["base.ref"]),
    },
    {
      term: "Bench",
      dev: plain(benchLabel(test.dev.bench)),
      base: plain(benchLabel(test.base.bench)),
    },
  ];
  for (const setting of SIDE_SETTINGS) {
    const cell = (side: "dev" | "base") => {
      const row = SIDE_SETTING_ROWS.find((r) => r.side === side && r.key === setting.key);
      const shown = row?.reportRow(test);
      return shown ? plain(shown.value, shown.paths) : undefined;
    };
    const dev = cell("dev");
    const base = cell("base");
    if (dev || base) pairs.push({ term: setting.sharedLabel, dev, base });
  }
  return pairs;
}

/** The settings the whole test shares. */
function testWideRows(test: Test): ConfigRow[] {
  return [
    { term: "Preset", value: test.preset ?? "None" },
    ...reportRows(test, "time"),
    { term: "Reference NPS", value: test.reference_nps.toLocaleString() },
    ...reportRows(test, "scaling"),
    ...reportRows(test, "rules"),
    ...reportRows(test, "scheduling"),
    ...(test.sprt ? sprtRows(test.sprt) : []),
    ...(test.spsa ? spsaRows(test.spsa) : []),
    { term: "Author", value: test.author },
    { term: "Created", value: dateTime(test.created_at) },
    { term: "Finished", value: test.finished_at ? dateTime(test.finished_at) : "–" },
  ];
}

function ConfigItem({
  test,
  term,
  value,
  testId,
  paths = [],
  tidy = false,
  tint = false,
  className,
}: ConfigRow & { test: Test; tidy?: boolean; tint?: boolean; className?: string }) {
  const { isOverride, isEdited } = cellMarks(test, paths);
  return (
    <div className={cn("flex items-center gap-3 border-b py-1.5", className)}>
      <dt className={cn("text-muted-foreground shrink-0", tidy ? "w-32 sm:w-44" : "w-28")}>
        {term}
      </dt>
      <dd
        className={cn("truncate font-mono", tint && "text-brand-tint font-medium")}
        data-testid={testId}
      >
        {value}
      </dd>
      {tidy ? (
        <span className="flex gap-1 *:ml-0">
          <Marks isOverride={isOverride} isEdited={isEdited} />
        </span>
      ) : (
        <Marks isOverride={isOverride} isEdited={isEdited} />
      )}
    </div>
  );
}

function Marks({ isOverride, isEdited }: { isOverride: boolean; isEdited: boolean }) {
  return (
    <>
      {isOverride && (
        <ConfigTag title="Set by the test's author" testId="override-tag">
          Override
        </ConfigTag>
      )}
      {isEdited && <ConfigTag title="Changed since the test was created">Edited</ConfigTag>}
    </>
  );
}

function TestWideList({ test, single = false }: { test: Test; single?: boolean }) {
  return (
    <dl className={cn("grid min-w-0 grid-cols-1 gap-x-6 text-sm", !single && "sm:grid-cols-2")}>
      {testWideRows(test).map((row) => (
        <ConfigItem key={row.term} test={test} tidy={single} {...row} />
      ))}
    </dl>
  );
}

/** Variant B: a Setting | Dev | Base table, Dev's differing values highlighted. */
function ComparedConfiguration({ test }: { test: Test }) {
  const spsa = test.type === "spsa";
  const pairs = sidePairs(test).filter(
    (pair) => !(pair.term === "Engine" && pair.dev?.key === pair.base?.key),
  );
  const valueCell = (cell: Cell | undefined, differs: boolean, dev: boolean) => {
    if (!cell) return <TableCell className="text-muted-foreground">–</TableCell>;
    const { isOverride, isEdited } = cellMarks(test, cell.paths);
    return (
      <TableCell className={cn("font-mono", differs && dev && "text-brand-tint font-medium")}>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="break-words">{cell.value}</span>
          <span className="flex gap-1 *:ml-0">
            <Marks isOverride={isOverride} isEdited={isEdited} />
          </span>
        </div>
      </TableCell>
    );
  };
  return (
    <div className="grid items-start gap-x-6 gap-y-4 lg:grid-cols-2">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-36">Setting</TableHead>
            <TableHead className="text-brand-tint">
              {spsa ? "Tuned configuration" : "Dev"}
            </TableHead>
            {!spsa && <TableHead>Base</TableHead>}
          </TableRow>
        </TableHeader>
        <TableBody>
          {pairs.map((pair) => {
            const differs = !spsa && pair.dev?.key !== pair.base?.key;
            return (
              <TableRow key={pair.term}>
                <TableCell className="text-muted-foreground whitespace-nowrap">
                  {pair.term}
                </TableCell>
                {valueCell(pair.dev, differs, true)}
                {!spsa && valueCell(pair.base, differs, false)}
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      <TestWideList test={test} single />
    </div>
  );
}

/** Variant C: the one list, with each Dev setting beside its Base counterpart. */
function PairedConfiguration({ test, tidy = false }: { test: Test; tidy?: boolean }) {
  if (tidy) return <TidyPairedConfiguration test={test} />;
  const spsa = test.type === "spsa";
  const items: ReactNode[] = [];
  for (const pair of sidePairs(test)) {
    const same = pair.dev?.key === pair.base?.key;
    if (pair.term === "Engine" && same) {
      items.push(<ConfigItem key="Engine" test={test} term="Engine" value={test.engine} />);
      items.push(<div key="Engine-filler" className="hidden border-b sm:block" />);
      continue;
    }
    for (const [side, cell] of [
      ["Dev", pair.dev],
      ["Base", spsa ? undefined : pair.base],
    ] as const) {
      const term = `${side} ${pair.term === "Revision" ? "" : pair.term.toLowerCase()}`.trim();
      items.push(
        cell ? (
          <ConfigItem key={term} test={test} term={term} value={cell.value} paths={cell.paths} />
        ) : (
          <div key={term} className="hidden border-b sm:block" />
        ),
      );
    }
  }
  return (
    <div className="space-y-4">
      <dl className="grid gap-x-6 text-sm sm:grid-cols-2">{items}</dl>
      <TestWideList test={test} />
    </div>
  );
}

/**
 * Variant D: C tidied. One grid for everything: Engine spans both columns, terms wide
 * enough not to wrap, tags beside their value, Dev's differing values in brand orange,
 * and the test-wide settings carry on in the same grid.
 */
function TidyPairedConfiguration({ test }: { test: Test }) {
  const spsa = test.type === "spsa";
  const items: ReactNode[] = [];
  const lower = (term: string) => term.replace(/^[A-Z](?=[a-z])/, (c) => c.toLowerCase());
  for (const pair of sidePairs(test)) {
    const same = pair.dev?.key === pair.base?.key;
    if (pair.term === "Engine" && same) {
      items.push(
        <ConfigItem
          key="Engine"
          test={test}
          term="Engine"
          value={test.engine}
          tidy
          className="sm:col-span-2"
        />,
      );
      continue;
    }
    for (const [side, cell] of [
      ["Dev", pair.dev],
      ["Base", spsa ? undefined : pair.base],
    ] as const) {
      // An SPSA test has one Tuned configuration: plain labels, as the form uses.
      const term = spsa
        ? pair.term
        : `${side} ${pair.term === "Revision" ? "" : lower(pair.term)}`.trim();
      items.push(
        cell ? (
          <ConfigItem
            key={term}
            test={test}
            term={term}
            value={cell.value}
            paths={cell.paths}
            tidy
            tint={side === "Dev" && !spsa && !same}
          />
        ) : spsa ? null : (
          <div key={term} className="hidden border-b sm:block" />
        ),
      );
    }
  }
  const wide = testWideRows(test);
  return (
    <dl className="grid grid-cols-1 gap-x-6 text-sm sm:grid-cols-2">
      {items}
      {wide.map((row) => (
        <ConfigItem key={row.term} test={test} tidy {...row} />
      ))}
    </dl>
  );
}
