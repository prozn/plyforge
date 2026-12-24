import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { useLiveDatagenRun } from "@/api/events";
import { ApiProblem } from "@/api/fetcher";
import {
  getDownloadTrainingDataUrl,
  getGetDatagenRunQueryKey,
  getListDatagenRunAuditEntriesQueryOptions,
  retryDatagenWorker,
  useGetDatagenRun,
  useGetEngine,
} from "@/api/generated";
import type { DatagenBlock, DatagenRun } from "@/api/generated/model";
import { Button, buttonVariants } from "@/components/ui/button";
import { inlineLink, itemLink } from "@/components/ui/link";
import { CountedTitle, Panel } from "@/components/ui/panel";
import { statLabel, statValue } from "@/components/ui/stat";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { count, dateTime } from "@/lib/format";
import { problemMessages } from "@/lib/problems";
import { cn } from "@/lib/utils";
import { DatagenActions } from "./DatagenActions";
import {
  datagenBlockLabel,
  dataSizeLabel,
  PAUSE_REASON_LABELS,
  positionsPerGame,
  progressLabel,
} from "./datagenLabels";
import { shortSha } from "./Field";
import { sizeLabel } from "./fileLabels";
import { History } from "./History";
import { StateBadge } from "./TestReport";
import { formatDuration, mayRetry, networkLabel } from "./testLabels";

const route = getRouteApi("/_app/datagen/$runId");
const appRoute = getRouteApi("/_app");

/** One Datagen run's page. It follows the run's event stream, so it updates in place. */
export function DatagenReport() {
  const { runId } = route.useParams();
  const { me } = appRoute.useRouteContext();
  useLiveDatagenRun(runId);
  // Refreshed each minute as well, since a lease running out sends no event but changes
  // the ETA.
  const query = useGetDatagenRun(runId, { query: { refetchInterval: 60_000 } });
  const run = query.data;
  if (query.error instanceof ApiProblem && query.error.status === 404) {
    return (
      <p className="text-muted-foreground text-sm">
        There is no Datagen run #{runId}.{" "}
        <Link to="/datagen" className={inlineLink}>
          All Datagen runs
        </Link>
      </p>
    );
  }
  if (!run) return null;

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-muted-foreground w-full text-sm">
          <Link to="/datagen" className={itemLink}>
            Datagen
          </Link>{" "}
          · #{run.id}
        </span>
        <h1 className="min-w-0 text-2xl font-semibold tracking-tight wrap-anywhere">
          {run.engine} <span className="text-brand-tint">{run.revision.ref}</span>
        </h1>
        <StateBadge test={{ state: run.state, verdict: null }} />
        {me && run.data_bytes > 0 && (
          <a
            href={getDownloadTrainingDataUrl(run.id)}
            download
            className={cn(buttonVariants({ variant: "outline", size: "sm" }), "ml-auto")}
            data-testid="download-training-data"
          >
            Download Training data ({sizeLabel(run.data_bytes)})
          </a>
        )}
        {run.pause_reason && (
          <p className="text-warning w-full text-sm" data-testid="datagen-pause-reason">
            {PAUSE_REASON_LABELS[run.pause_reason]}. The run can be resumed once Training data is
            deleted or an admin raises the cap.
          </p>
        )}
        {me && <DatagenActions run={run} me={me} />}
      </header>

      <Stats run={run} />

      <Panel title="Configuration">
        <dl className="grid gap-x-6 text-sm md:grid-cols-2">
          {configuration(run).map(([term, value]) => (
            <div key={term} className="flex gap-3 border-b py-1.5">
              <dt className="text-muted-foreground w-32 shrink-0 sm:w-40">{term}</dt>
              <dd className="min-w-0 font-mono wrap-anywhere">{value}</dd>
            </div>
          ))}
        </dl>
      </Panel>

      {run.blocks.length > 0 && <Blocked run={run} />}

      {me && (
        <History
          of="Datagen run"
          entries={(params) => getListDatagenRunAuditEntriesQueryOptions(run.id, params)}
          testId="datagen-history"
        />
      )}
    </div>
  );
}

function Stats({ run }: { run: DatagenRun }) {
  const stats: [label: string, value: string, note?: string][] = [
    ["Positions", count(run.positions), `${progressLabel(run)} of ${count(run.target_positions)}`],
    ["Games", count(run.games), `in ${count(run.chunks)} ${run.chunks === 1 ? "Chunk" : "Chunks"}`],
    ["Data size", dataSizeLabel(run)],
    ["Positions per game", positionsPerGame(run)],
    [
      "ETA",
      formatDuration(run.eta_seconds),
      `${count(run.workers)} ${run.workers === 1 ? "worker" : "workers"} playing`,
    ],
  ];
  return (
    <dl className="bg-card grid grid-cols-2 gap-4 rounded-lg border p-4 md:grid-cols-5">
      {stats.map(([label, value, note]) => (
        <div key={label} data-testid={`datagen-${label.toLowerCase().replaceAll(" ", "-")}`}>
          <dt className={statLabel}>{label}</dt>
          <dd>
            <div className={cn(statValue, "text-xl wrap-anywhere")}>{value}</div>
            {note && <div className="text-muted-foreground text-xs">{note}</div>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function configuration(run: DatagenRun): [term: string, value: ReactNode][] {
  const { ref, sha, bench, bench_typed } = run.revision;
  return [
    ["Revision", <span key="revision" title={sha}>{`${ref} (${shortSha(sha)})`}</span>],
    ["Bench", bench === null ? "–" : `${count(bench)}${bench_typed ? " (typed)" : ""}`],
    ["Network", run.network === null ? "None" : networkLabel(run.network)],
    ["Build profile", run.build_profile],
    ["Games per Chunk", count(run.games_per_chunk)],
    ["Extra arguments", run.extra_args || "None"],
    ["Priority", run.priority],
    ["Throughput", run.throughput],
    ["Author", run.author],
    ["Created", dateTime(run.created_at)],
    ["Finished", run.finished_at === null ? "–" : dateTime(run.finished_at)],
  ];
}

/** The workers Blocked from the run, and why, with Retry for those who may retry. */
function Blocked({ run }: { run: DatagenRun }) {
  const { me } = appRoute.useRouteContext();
  const owners = useGetEngine(run.engine).data?.owners ?? [];
  const canRetry = me !== null && mayRetry(run, owners, me);
  return (
    <Panel
      title={<CountedTitle label="Blocked workers" count={run.blocks.length} />}
      hint="They get no more of this run until they restart or someone retries them"
    >
      <Table data-testid="datagen-blocks">
        <TableHeader>
          <TableRow>
            <TableHead>Worker</TableHead>
            <TableHead>Owner</TableHead>
            <TableHead>Reason</TableHead>
            <TableHead>Since</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {run.blocks.map((block) => (
            <BlockRow key={block.worker_id} runId={run.id} block={block} canRetry={canRetry} />
          ))}
        </TableBody>
      </Table>
    </Panel>
  );
}

function BlockRow({
  runId,
  block,
  canRetry,
}: {
  runId: number;
  block: DatagenBlock;
  canRetry: boolean;
}) {
  const queryClient = useQueryClient();
  const retry = useMutation({
    mutationFn: () => retryDatagenWorker(runId, block.worker_id),
    onSuccess: (run) => {
      queryClient.setQueryData<DatagenRun>(getGetDatagenRunQueryKey(runId), run);
    },
  });
  return (
    <TableRow>
      <TableCell className="font-medium">{block.worker}</TableCell>
      <TableCell>{block.owner}</TableCell>
      <TableCell>
        <div className="flex items-center gap-2">
          <span className="text-negative">{datagenBlockLabel(block)}</span>
          {canRetry && (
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
        {retry.error && (
          <div className="text-negative text-xs">{problemMessages(retry.error).join(" ")}</div>
        )}
      </TableCell>
      <TableCell className="text-muted-foreground text-xs whitespace-nowrap">
        {dateTime(block.since)}
      </TableCell>
    </TableRow>
  );
}
