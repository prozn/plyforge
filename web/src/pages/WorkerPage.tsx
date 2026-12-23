import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { type ReactNode, useState } from "react";
import { useLiveWorkers } from "@/api/events";
import { ApiProblem } from "@/api/fetcher";
import {
  disableWorker,
  enableWorker,
  getGetWorkerQueryKey,
  retryWorkerBlock,
  retryWorkerBlocks,
  useGetWorker,
} from "@/api/generated";
import type {
  LiveBatch,
  SlotSpeeds,
  WorkerBatch,
  WorkerBatchStatus,
  WorkerBlock,
  WorkerCoreClass,
  WorkerDetail,
  WorkerDisabled,
  WorkerTest,
} from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { inlineLink, itemLink } from "@/components/ui/link";
import { CountedTitle, Panel } from "@/components/ui/panel";
import { count } from "@/lib/format";
import { problemMessages } from "@/lib/problems";
import { useNow } from "@/lib/useNow";
import { cn } from "@/lib/utils";
import { ContributionTotals } from "./ContributionTotals";
import { ComparisonText } from "./dashboardCells";
import { comparisonText } from "./dashboardLabels";
import { StateBadge } from "./TestReport";
import { OS_LABELS, ProblemBadges, sinceLabel, WorkerStateBadge } from "./Workers";
import {
  blockLabel,
  coreUseLabel,
  cpuListLabel,
  laneLabel,
  leaseLabel,
  liveBatchesLabel,
  npsLabel,
  workerComparison,
} from "./workerLabels";

const route = getRouteApi("/_app/workers/$workerId");

/** The Batches the history lists, newest first: as many as the API sends. */
const RECENT_BATCHES = 10;

/** One worker, Report style, at the app's full width: its contribution, Blocks,
 * the Batches it plays, Capabilities, core layout and recent Batches, live. */
export function WorkerPage() {
  const { workerId } = route.useParams();
  useLiveWorkers(workerId);
  const query = useGetWorker(workerId, { query: { refetchInterval: 60_000 } });
  if (query.error instanceof ApiProblem && query.error.status === 404) {
    return (
      <section className="py-16 text-center">
        <h1 className="text-2xl font-semibold tracking-tight">No such worker</h1>
        <Link to="/workers" className={cn(inlineLink, "mt-2 inline-block text-sm")}>
          All workers
        </Link>
      </section>
    );
  }
  const worker = query.data;
  if (!worker) return null;
  const coreUse = coreUseLabel(worker.core_classes);
  const liveBatches = liveBatchesLabel(worker.live_batch_count);
  return (
    <div className="space-y-4">
      <Link to="/workers" className="text-muted-foreground hover:text-foreground text-sm">
        ← Workers
      </Link>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">{worker.name}</h1>
          <span className="text-muted-foreground font-mono text-sm">
            {worker.token_label === null ? worker.id.slice(0, 8) : worker.id}
          </span>
          <WorkerStateBadge state={worker.state} />
          <ProblemBadges worker={worker} />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <RetryAll worker={worker} />
          <Disable worker={worker} />
        </div>
      </div>
      {worker.disabled && <DisabledBanner worker={worker} disabled={worker.disabled} />}
      <p className="text-muted-foreground text-sm">
        {worker.owner}
        {worker.token_label !== null &&
          ` · token “${worker.token_label}”${worker.token_revoked ? " (revoked)" : ""}`}
        {" · "}
        {worker.cpu ?? "Unknown CPU"}
        {coreUse && ` · ${coreUse}`} ·{" "}
        {worker.state === "playing" && worker.current_test ? (
          <>
            playing{" "}
            <Link
              to="/tests/$testId"
              params={{ testId: worker.current_test.id }}
              className={cn(itemLink, "font-medium")}
            >
              {comparisonText(workerComparison(worker.current_test))}
            </Link>
            {liveBatches && ` (${liveBatches})`}
          </>
        ) : (
          worker.state
        )}{" "}
        · last seen {sinceLabel(worker.last_seen_at)}
      </p>
      <ContributionTotals totals={worker.contribution} />
      {worker.blocks.length > 0 && (
        <Panel title={`Blocks (${worker.blocks.length})`}>
          <Blocks worker={worker} />
        </Panel>
      )}
      {worker.live_batches.length > 0 && (
        <Panel title={<CountedTitle label="Live batches" count={worker.live_batches.length} />}>
          <LiveBatches batches={worker.live_batches} />
        </Panel>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Capabilities">
          <Capabilities worker={worker} />
        </Panel>
        <Panel title="Core layout">
          <CoreLayout worker={worker} />
        </Panel>
      </div>
      <Panel title="Recent batches" hint={`The newest ${RECENT_BATCHES} no longer played`}>
        <Batches batches={worker.batches} />
      </Panel>
    </div>
  );
}

/** Puts the worker page a retry, disable or enable returned in the cache. */
function useWorkerAction<T = void>(
  workerId: string,
  action: (variables: T) => Promise<WorkerDetail>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: action,
    onSuccess: (page) => queryClient.setQueryData(getGetWorkerQueryKey(workerId), page),
  });
}

function RetryAll({ worker }: { worker: WorkerDetail }) {
  const retry = useWorkerAction(worker.id, () => retryWorkerBlocks(worker.id));
  if (!worker.may_retry_all || worker.blocks.length === 0) return null;
  return (
    <div className="flex items-center gap-2">
      {retry.error && (
        <span className="text-sm text-negative">{problemMessages(retry.error).join(" ")}</span>
      )}
      <Button variant="outline" size="sm" disabled={retry.isPending} onClick={() => retry.mutate()}>
        Retry all blocks
      </Button>
    </div>
  );
}

/** Says the worker gets no work, who disabled it and why, with Re-enable for those who
 * may. */
function DisabledBanner({ worker, disabled }: { worker: WorkerDetail; disabled: WorkerDisabled }) {
  const enable = useWorkerAction(worker.id, () => enableWorker(worker.id));
  return (
    <section
      className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-negative/40 bg-negative/5 px-3 py-2"
      data-testid="worker-disabled-banner"
    >
      <div className="min-w-0 text-sm">
        <p className="font-medium text-negative">
          Disabled by {disabled.by} {sinceLabel(disabled.since)}
        </p>
        <p className="break-words">{disabled.reason}</p>
        <p className="text-muted-foreground text-xs">
          It gets no work until{" "}
          {disabled.level === "owner" ? "its owner re-enables it" : "an approver re-enables it"}.
        </p>
      </div>
      {worker.may_enable && (
        <div className="flex items-center gap-2">
          {enable.error && (
            <span className="text-sm text-negative">{problemMessages(enable.error).join(" ")}</span>
          )}
          <Button
            variant="outline"
            size="sm"
            disabled={enable.isPending}
            onClick={() => enable.mutate()}
          >
            Re-enable
          </Button>
        </div>
      )}
    </section>
  );
}

/** Disable the worker, with a reason, for its owner and approvers. */
function Disable({ worker }: { worker: WorkerDetail }) {
  const [open, setOpen] = useState(false);
  const disable = useWorkerAction(worker.id, (reason: string) =>
    disableWorker(worker.id, { reason }),
  );
  if (!worker.may_disable) return null;
  if (!open) {
    return (
      <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
        {worker.disabled ? "Disable as approver…" : "Disable…"}
      </Button>
    );
  }
  return (
    <form
      className="flex flex-wrap items-center gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        const reason = new FormData(event.currentTarget).get("reason");
        disable.mutate(typeof reason === "string" ? reason : "", {
          onSuccess: () => setOpen(false),
        });
      }}
    >
      <Input
        name="reason"
        aria-label="Reason"
        placeholder="Reason"
        required
        maxLength={500}
        className="h-8 w-64"
        autoFocus
      />
      <Button type="submit" size="sm" disabled={disable.isPending}>
        Disable
      </Button>
      <Button type="button" variant="ghost" size="sm" onClick={() => setOpen(false)}>
        Cancel
      </Button>
      {disable.error && (
        <span className="w-full text-sm text-negative">
          {problemMessages(disable.error).join(" ")}
        </span>
      )}
    </form>
  );
}

/** A test's ID and comparison, as one link to its page. */
function TestLink({ test }: { test: WorkerTest }) {
  return (
    <Link
      to="/tests/$testId"
      params={{ testId: test.id }}
      className={cn(itemLink, "flex min-w-0 items-baseline gap-2")}
    >
      <span className="text-muted-foreground font-mono text-xs">#{test.id}</span>
      <ComparisonText shown={workerComparison(test)} inline />
    </Link>
  );
}

function Blocks({ worker }: { worker: WorkerDetail }) {
  return (
    <table className="w-full text-sm" data-testid="worker-blocks">
      <tbody>
        {worker.blocks.map((block) => (
          <BlockRow key={block.test.id} workerId={worker.id} block={block} />
        ))}
      </tbody>
    </table>
  );
}

function BlockRow({ workerId, block }: { workerId: string; block: WorkerBlock }) {
  const retry = useWorkerAction(workerId, () => retryWorkerBlock(workerId, block.test.id));
  return (
    <tr className="border-t align-top first:border-0">
      <td className="max-w-80 py-1.5 pr-3">
        <TestLink test={block.test} />
      </td>
      <td className="py-1.5 pr-3">
        <StateBadge test={block.test} />
      </td>
      <td className="py-1.5 pr-3 break-words text-negative">{blockLabel(block.block)}</td>
      <td className="text-muted-foreground py-1.5 pr-3 whitespace-nowrap">
        {sinceLabel(block.block.since)}
      </td>
      <td className="py-1.5 text-right whitespace-nowrap">
        <div className="flex items-center justify-end gap-2">
          {block.build_log && (
            <Link
              className={inlineLink}
              to="/tests/$testId/workers/$workerId/build-log"
              params={{ testId: block.test.id, workerId }}
            >
              Build log
            </Link>
          )}
          {block.may_retry && (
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
          <div className="text-xs text-negative">{problemMessages(retry.error).join(" ")}</div>
        )}
      </td>
    </tr>
  );
}

function KeyValues({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="text-sm">
      {rows.map(([term, value]) => (
        <div key={term} className="flex gap-3 border-b py-1 last:border-0">
          <dt className="text-muted-foreground w-28 shrink-0">{term}</dt>
          <dd className="min-w-0 break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const NONE = <span className="text-muted-foreground">none</span>;

function Capabilities({ worker }: { worker: WorkerDetail }) {
  const tools = Object.entries(worker.tools);
  return (
    <KeyValues
      rows={[
        ["OS", `${OS_LABELS[worker.os]} · ${worker.arch}`],
        ["CPU", worker.cpu ?? "Unknown"],
        ["Logical CPUs", worker.cpus === null ? "Unknown" : String(worker.cpus)],
        ["Memory", worker.ram_mb === null ? "Unknown" : `${(worker.ram_mb / 1024).toFixed(1)} GB`],
        ["Syzygy", worker.syzygy === null ? NONE : `${worker.syzygy}-man`],
        [
          "Tools",
          tools.length === 0 ? (
            NONE
          ) : (
            <span key="tools" className="font-mono text-xs">
              {tools.map(([name, version]) => `${name} ${version}`).join(" · ")}
            </span>
          ),
        ],
        [
          "CPU flags",
          worker.cpu_flags.length === 0 ? (
            NONE
          ) : (
            <span key="flags" className="font-mono text-xs">
              {worker.cpu_flags.join(" ")}
            </span>
          ),
        ],
        [
          "Version",
          <span key="version" className={cn(worker.out_of_date && "text-warning")}>
            {worker.version}
            {worker.out_of_date && " (differs from the instance's)"}
          </span>,
        ],
        ["First seen", new Date(worker.created_at).toLocaleString()],
      ]}
    />
  );
}

/** Cells shown per class at most; a bigger class says how many more it has. */
const MAX_CELLS = 64;
/** Each Core class's colour, fastest first, solid for a core in use and faint for an idle
 * one. A class past the last reuses it: each cell's title names its class. */
const CLASS_TONES = [
  ["bg-series-1", "bg-series-1/20"],
  ["bg-series-2", "bg-series-2/20"],
  ["bg-series-3", "bg-series-3/20"],
] as const;
/** For a worker that couldn't tell its Core classes apart. */
const UNKNOWN_TONES = ["bg-warning", "bg-muted"] as const;

function classTones(index: number, known: boolean): readonly [string, string] {
  if (!known) return UNKNOWN_TONES;
  return CLASS_TONES[index] ?? CLASS_TONES[2];
}

/** A square per physical core, lit for the cores the worker plays on, one colour a class. */
function CoreMap({ classes, known }: { classes: WorkerCoreClass[]; known: boolean }) {
  return (
    <div className="flex max-w-60 flex-wrap gap-0.5" role="img" aria-label="Core map">
      {classes.flatMap((c, i) => {
        const [on, off] = classTones(i, known);
        const cells = Array.from({ length: Math.min(c.cores, MAX_CELLS) }, (_, n) => (
          <span
            // biome-ignore lint/suspicious/noArrayIndexKey: cells are positions, never reordered
            key={`${c.name}-${n}`}
            className={cn("size-3 rounded-[2px]", n < c.in_use ? on : off)}
            title={`${c.name}: core ${n + 1}${n < c.in_use ? ", in use" : ""}`}
          />
        ));
        if (c.cores > MAX_CELLS) {
          cells.push(
            <span key={`${c.name}-more`} className="text-muted-foreground ml-1 text-[10px]">
              +{c.cores - MAX_CELLS}
            </span>,
          );
        }
        return cells;
      })}
    </div>
  );
}

function CoreLayout({ worker }: { worker: WorkerDetail }) {
  const coreUse = coreUseLabel(worker.core_classes);
  return (
    <div className="space-y-4 text-sm">
      {coreUse === null ? (
        <p className="text-muted-foreground">
          This worker's version doesn't report its core layout.
        </p>
      ) : (
        <div className="flex flex-wrap items-start gap-4">
          <CoreMap classes={worker.core_classes} known={worker.topology_known} />
          <div className="space-y-1">
            <div>{coreUse}</div>
            <div className="text-muted-foreground text-xs">
              CPUs in use:{" "}
              <span className="font-mono">
                {worker.cpu_list ? cpuListLabel(worker.cpu_list) : "not pinned"}
              </span>
            </div>
            <ul className="text-muted-foreground text-xs">
              {worker.core_classes.map((c, i) => (
                <li key={c.name} className="flex items-baseline gap-1.5">
                  <span
                    className={cn(
                      "size-2 shrink-0 self-center rounded-[2px]",
                      classTones(i, worker.topology_known)[0],
                    )}
                  />
                  <span>
                    {c.name}: {c.in_use} of {c.cores} cores in use
                    {c.cpus > c.cores && `, ${c.cpus} CPUs`}
                    {c.cpu_list && <span className="font-mono"> ({cpuListLabel(c.cpu_list)})</span>}
                  </span>
                </li>
              ))}
            </ul>
            {!worker.topology_known && (
              <p className="text-xs text-warning">
                The worker couldn't tell its Core classes or SMT siblings.
              </p>
            )}
          </div>
        </div>
      )}
      <SlotSpeedBars speeds={worker.slot_speeds} />
    </div>
  );
}

/** A bar per game slot, its height the slot's bench speed, slow slots marked. */
function SlotSpeedBars({ speeds }: { speeds: SlotSpeeds | null }) {
  if (!speeds) return <p className="text-muted-foreground text-xs">No bench yet.</p>;
  const max = Math.max(...speeds.slots.map((slot) => slot.nps));
  return (
    <div>
      <div className="text-muted-foreground mb-1 text-xs">
        Bench NPS per slot (mean {npsLabel(speeds.mean)}, spread {(speeds.spread * 100).toFixed(0)}
        %)
      </div>
      <div className="flex h-14 items-end gap-0.5" data-testid="slot-nps">
        {speeds.slots.map((slot, i) => (
          <div
            // biome-ignore lint/suspicious/noArrayIndexKey: slot i is the i-th bar
            key={i}
            title={`slot ${i}: ${count(Math.round(slot.nps))} nps${slot.slow ? ", slow" : ""}`}
            className={cn("min-w-[3px] flex-1 rounded-t", slot.slow ? "bg-warning" : "bg-progress")}
            style={{ height: `${(slot.nps / max) * 100}%` }}
          />
        ))}
      </div>
    </div>
  );
}

/** Every live Batch the worker holds, a row for each of its Lanes. */
function LiveBatches({ batches }: { batches: LiveBatch[] }) {
  // A worker gone quiet changes nothing on the page, but its leases still run down.
  const now = useNow(1000);
  return (
    <div className="overflow-x-auto">
      <table
        className="w-full min-w-[44rem] text-sm tabular-nums"
        data-testid="worker-live-batches"
      >
        <thead className="text-muted-foreground text-left text-xs">
          <tr>
            <th className="py-1 font-medium">Batch</th>
            <th className="font-medium">Lane</th>
            <th className="font-medium">Test</th>
            <th className="text-right font-medium">Pairs</th>
            <th className="pl-4 font-medium">Result</th>
            <th className="text-right font-medium">Lease</th>
            <th className="text-right font-medium">Started</th>
          </tr>
        </thead>
        <tbody>
          {batches.map((batch) => (
            <tr key={batch.id} className="border-t">
              <td className="text-muted-foreground py-1 font-mono text-xs">{batch.id}</td>
              <td className="pr-3">{laneLabel(batch)}</td>
              <td className="max-w-80 pr-3">
                <TestLink test={batch.test} />
              </td>
              <td className="text-right whitespace-nowrap">
                {batch.finished_pairs} / {batch.pairs}
              </td>
              <td className="pl-4 whitespace-nowrap">{winsLossesDraws(batch)}</td>
              <td
                className="text-right whitespace-nowrap"
                title="Each report extends it; if it runs out, the unfinished pairs go back to the test"
              >
                {leaseLabel(batch.lease_expires_at, now)}
              </td>
              <td className="text-muted-foreground text-right whitespace-nowrap">
                {sinceLabel(batch.created_at, now)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Batches({ batches }: { batches: WorkerBatch[] }) {
  if (batches.length === 0) {
    return <p className="text-muted-foreground text-sm">No earlier batches.</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[36rem] text-sm tabular-nums" data-testid="worker-batches">
        <thead className="text-muted-foreground text-left text-xs">
          <tr>
            <th className="py-1 font-medium">Batch</th>
            <th className="font-medium">Test</th>
            <th className="font-medium">State</th>
            <th className="text-right font-medium">Pairs</th>
            <th className="pl-4 font-medium">Result</th>
            <th className="text-right font-medium">Started</th>
          </tr>
        </thead>
        <tbody>
          {batches.map((batch) => (
            <tr key={batch.id} className="border-t">
              <td className="text-muted-foreground py-1 font-mono text-xs">{batch.id}</td>
              <td className="max-w-80 pr-3">
                <TestLink test={batch.test} />
              </td>
              <td className="pr-3">
                <StateBadge test={batch.test} />
              </td>
              <td className="text-right">
                {batch.finished_pairs} / {batch.pairs}
              </td>
              <td
                className={cn(
                  "pl-4",
                  (batch.status === "expired" || batch.status === "blocked") && "text-warning",
                )}
              >
                {batchResult(batch)}
              </td>
              <td className="text-muted-foreground text-right whitespace-nowrap">
                {sinceLabel(batch.created_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function winsLossesDraws(batch: Pick<WorkerBatch, "wins" | "losses" | "draws">): string {
  return `+${batch.wins} −${batch.losses} =${batch.draws}`;
}

/** What became of a Batch that ended with pairs unfinished. */
const UNFINISHED_LABELS: Record<Exclude<WorkerBatchStatus, "finished">, string> = {
  expired: "lease expired, pairs returned",
  blocked: "stopped by a Block, pairs returned",
  stopped: "stopped early, pairs returned",
  superseded: "left for a newer batch",
};

function batchResult(batch: WorkerBatch): string {
  const wld = winsLossesDraws(batch);
  return batch.status === "finished" ? wld : `${UNFINISHED_LABELS[batch.status]} (${wld})`;
}
