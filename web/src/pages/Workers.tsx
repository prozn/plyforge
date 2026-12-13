import { keepPreviousData } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { type ComponentProps, type ReactNode, useEffect, useState } from "react";
import { useLiveWorkers } from "@/api/events";
import { useGetWorkerTotals, useListWorkers } from "@/api/generated";
import type { WorkerDisabled, WorkerRow, WorkerState } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { copyText } from "@/lib/clipboard";
import { count } from "@/lib/format";
import { cn } from "@/lib/utils";
import { PageHeader } from "./Field";
import { Pager } from "./Pager";
import {
  coreUseLabel,
  disabledLabel,
  npsLabel,
  PROBLEM_HINTS,
  problemLabel,
  SEVERE_PROBLEMS,
} from "./workerLabels";

const route = getRouteApi("/_app");

// Playing and Idle share one paged list, Playing first.
const ACTIVE_PAGE = 50;
const DISABLED_PAGE = 25;
const OFFLINE_PAGE = 25;
/** Where this browser keeps a member's "Mine" toggle. */
const mineKey = (username: string) => `plyforge.workers.mine.${username}`;

/** The Workers table: the fleet's totals, then every worker by state, live. */
export function Workers() {
  useLiveWorkers();
  const { me } = route.useRouteContext();
  const [mine, setMine] = useStoredToggle(me ? mineKey(me.username) : undefined);
  const [showOffline, setShowOffline] = useState(false);
  const [activeOffset, setActiveOffset] = useState(0);
  const [disabledOffset, setDisabledOffset] = useState(0);
  const [offset, setOffset] = useState(0);
  // Refreshed each minute as well, since a worker going quiet sends no event but moves
  // it to Offline.
  const active = useListWorkers(
    { section: "active", mine, limit: ACTIVE_PAGE, offset: activeOffset },
    { query: { placeholderData: keepPreviousData, refetchInterval: 60_000 } },
  );
  const disabled = useListWorkers(
    { section: "disabled", mine, limit: DISABLED_PAGE, offset: disabledOffset },
    { query: { placeholderData: keepPreviousData, refetchInterval: 60_000 } },
  );
  const offline = useListWorkers(
    { section: "offline", mine, limit: OFFLINE_PAGE, offset },
    { query: { placeholderData: keepPreviousData, refetchInterval: 60_000 } },
  );

  const rows = active.data?.items ?? [];
  const sections: [string, WorkerRow[]][] = [
    ["Playing", rows.filter((w) => w.state === "playing")],
    ["Idle", rows.filter((w) => w.state === "idle")],
  ];
  const activeTotal = active.data?.total ?? 0;
  // A page holds only part of a section, so its count would mislead.
  const activePaged = activeTotal > ACTIVE_PAGE;
  const disabledTotal = disabled.data?.total ?? 0;
  const offlineTotal = offline.data?.total ?? 0;
  const none =
    active.data &&
    disabled.data &&
    offline.data &&
    rows.length === 0 &&
    disabledTotal === 0 &&
    offlineTotal === 0;

  return (
    <>
      <PageHeader title="Workers">
        {me && (
          <label className="flex items-center gap-1.5 text-sm">
            <input
              type="checkbox"
              checked={mine}
              onChange={(event) => {
                setMine(event.target.checked);
                setActiveOffset(0);
                setDisabledOffset(0);
                setOffset(0);
              }}
            />
            Mine
          </label>
        )}
        {me && <ConnectWorker />}
      </PageHeader>
      <Totals />
      {none ? (
        <p className="text-muted-foreground mt-6 rounded-xl border border-dashed px-6 py-12 text-center text-sm">
          {mine ? "None of your workers has connected yet." : "No worker has connected yet."} Create
          a worker token, then connect a worker with it.
        </p>
      ) : (
        <div className="mt-6 overflow-x-auto" data-testid="workers-table">
          <table className="w-full min-w-[72rem] text-sm">
            <thead className="text-muted-foreground text-left text-xs">
              <tr>
                {HEADINGS.map(([heading, className]) => (
                  <th key={heading} className={cn("px-2 py-1 font-normal", className)}>
                    {heading}
                  </th>
                ))}
              </tr>
            </thead>
            {sections.map(([title, items]) =>
              items.length === 0 ? null : (
                <Section key={title} title={title} total={activePaged ? undefined : items.length}>
                  {items.map((worker) => (
                    <Row key={worker.id} worker={worker} />
                  ))}
                </Section>
              ),
            )}
            {activePaged && (
              <PagerRow
                page={{ total: activeTotal, offset: activeOffset }}
                size={ACTIVE_PAGE}
                onOffset={setActiveOffset}
              />
            )}
            {disabledTotal > 0 && (
              <Section title="Disabled" total={disabledTotal}>
                {disabled.data?.items.map((worker) => (
                  <Row key={worker.id} worker={worker} />
                ))}
              </Section>
            )}
            <PagerRow
              page={{ total: disabledTotal, offset: disabledOffset }}
              size={DISABLED_PAGE}
              onOffset={setDisabledOffset}
            />
            {offlineTotal > 0 && (
              <Section
                title="Offline"
                total={offlineTotal}
                toggle={
                  <button
                    type="button"
                    className="ml-2 text-sky-600 normal-case dark:text-sky-400"
                    onClick={() => setShowOffline(!showOffline)}
                  >
                    {showOffline ? "hide" : "show"}
                  </button>
                }
              >
                {showOffline &&
                  offline.data?.items.map((worker) => <Row key={worker.id} worker={worker} />)}
              </Section>
            )}
            {showOffline && (
              <PagerRow
                page={{ total: offlineTotal, offset }}
                size={OFFLINE_PAGE}
                onOffset={setOffset}
                newestFirst
              />
            )}
          </table>
        </div>
      )}
    </>
  );
}

/** A toggle kept in this browser, where storage allows. */
function useStoredToggle(key: string | undefined): [boolean, (value: boolean) => void] {
  const [value, setValue] = useState(() => {
    try {
      return key !== undefined && localStorage.getItem(key) === "1";
    } catch {
      return false;
    }
  });
  useEffect(() => {
    if (key === undefined) return;
    try {
      localStorage.setItem(key, value ? "1" : "0");
    } catch {
      // Storage may be blocked; the toggle then lasts until the page is left.
    }
  }, [key, value]);
  return [value, setValue];
}

/** The one-line command that connects a worker, to copy, with a token of one's own. */
function ConnectWorker() {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const command = `uvx plyforge-worker --url ${window.location.origin} --token <worker token>`;
  return (
    <div className="relative">
      <Button size="sm" onClick={() => setOpen(!open)} aria-expanded={open}>
        Connect a worker
      </Button>
      {open && (
        <div className="bg-background absolute right-0 z-10 mt-2 w-[min(32rem,calc(100vw-2rem))] space-y-2 rounded-lg border p-3 text-sm shadow-lg">
          <p>
            Run this on the machine, with a token from{" "}
            <Link to="/worker-tokens" className="underline underline-offset-2">
              Worker tokens
            </Link>
            . It needs uv, git, make and a C/C++ compiler.
          </p>
          <code className="bg-muted block rounded px-2 py-1.5 font-mono text-xs break-all">
            {command}
          </code>
          <Button
            variant="outline"
            size="sm"
            onClick={async () => setCopied(await copyText(command))}
          >
            {copied ? "Copied" : "Copy"}
          </Button>
        </div>
      )}
    </div>
  );
}

function Totals() {
  const totals = useGetWorkerTotals({ query: { refetchInterval: 60_000 } }).data;
  if (!totals) return <div className="h-5" />;
  const item = (value: number, label: ReactNode) => (
    <span>
      <b className="text-foreground font-semibold">{count(value)}</b> {label}
    </span>
  );
  return (
    <div
      className="text-muted-foreground flex flex-wrap gap-x-6 gap-y-1 text-sm tabular-nums"
      data-testid="worker-totals"
    >
      <span>
        <b className="text-foreground font-semibold">{count(totals.playing)}</b> playing /{" "}
        <b className="text-foreground font-semibold">{count(totals.connected)}</b> connected
      </span>
      {item(totals.threads_busy, "threads busy")}
      {item(totals.blocked, "with blocks")}
      {item(totals.out_of_date, `out of date (instance ${totals.server_version})`)}
      {totals.needs_upgrade > 0 && item(totals.needs_upgrade, "need an upgrade")}
    </div>
  );
}

const HEADINGS = [
  ["Worker", ""],
  ["Owner · token", ""],
  ["Current test", ""],
  ["CPU", ""],
  ["Cores", ""],
  ["Threads", "text-right"],
  ["Bench NPS", "text-right"],
  ["Version", ""],
  ["Games 7d", "text-right"],
  ["Last seen", ""],
] as const;

/** A Pager under a section of the table, once the section doesn't fit on one page. */
function PagerRow(props: ComponentProps<typeof Pager>) {
  // Kept while past the last page, so the Pager can go back to one the section still has.
  if (props.page && props.page.total <= props.size && props.page.offset === 0) return null;
  return (
    <tbody>
      <tr>
        <td colSpan={HEADINGS.length}>
          <Pager {...props} />
        </td>
      </tr>
    </tbody>
  );
}

function Section({
  title,
  total,
  toggle,
  children,
}: {
  title: string;
  total?: number;
  toggle?: ReactNode;
  children: ReactNode;
}) {
  return (
    <tbody aria-label={title}>
      <tr>
        <td
          colSpan={HEADINGS.length}
          className="text-muted-foreground px-2 pt-4 pb-1 text-xs font-medium tracking-wider uppercase"
        >
          {title} {total !== undefined && <span className="tabular-nums opacity-70">{total}</span>}
          {toggle}
        </td>
      </tr>
      {children}
    </tbody>
  );
}

function Row({ worker }: { worker: WorkerRow }) {
  const navigate = useNavigate();
  const open = () => navigate({ to: "/workers/$workerId", params: { workerId: worker.id } });
  return (
    <tr
      className="hover:bg-muted/50 cursor-pointer border-t align-top"
      onClick={open}
      data-testid="worker-row"
    >
      <td className="px-2 py-1.5">
        <Link
          to="/workers/$workerId"
          params={{ workerId: worker.id }}
          className="font-medium underline-offset-4 hover:underline"
          onClick={(event) => event.stopPropagation()}
        >
          {worker.name}
        </Link>
        <div className="text-muted-foreground font-mono text-[11px]">{worker.id.slice(0, 8)}</div>
      </td>
      <td className="px-2 py-1.5">
        {worker.owner}
        <div className="text-muted-foreground text-xs">
          {worker.token_label}
          {worker.token_revoked && " (revoked)"}
        </div>
      </td>
      <td className="px-2 py-1.5">
        {worker.current_test ? (
          <Link
            to="/tests/$testId"
            params={{ testId: worker.current_test.id }}
            className="text-sky-600 underline-offset-4 hover:underline dark:text-sky-400"
            onClick={(event) => event.stopPropagation()}
          >
            {testName(worker.current_test)}
          </Link>
        ) : (
          <span className="text-muted-foreground">–</span>
        )}
        {worker.disabled && <DisabledBadge disabled={worker.disabled} className="mt-0.5" full />}
        <ProblemBadges worker={worker} className="mt-0.5" />
      </td>
      <td className="max-w-56 px-2 py-1.5">
        <div className="truncate">{worker.cpu ?? "Unknown CPU"}</div>
        <div className="text-muted-foreground text-xs">
          {OS_LABELS[worker.os]} · {worker.arch}
        </div>
      </td>
      <td className="px-2 py-1.5 whitespace-nowrap">{coreUseLabel(worker.core_classes) ?? "–"}</td>
      <td className="px-2 py-1.5 text-right tabular-nums">{worker.threads}</td>
      <td className="px-2 py-1.5 text-right tabular-nums">
        {worker.bench_nps === null ? "–" : npsLabel(worker.bench_nps)}
      </td>
      <td
        className={cn(
          "px-2 py-1.5",
          worker.out_of_date ? "text-amber-600 dark:text-amber-400" : "text-muted-foreground",
        )}
        title={worker.out_of_date ? "Differs from the instance's version" : undefined}
      >
        {worker.version}
      </td>
      <td className="px-2 py-1.5 text-right tabular-nums">{count(worker.games_7d)}</td>
      <td className="text-muted-foreground px-2 py-1.5 whitespace-nowrap">
        {sinceLabel(worker.last_seen_at)}
      </td>
    </tr>
  );
}

export const OS_LABELS = { linux: "Linux", windows: "Windows", macos: "macOS" } as const;

/** A test as the worker pages name it: `#412 Title`, or by its Engine and Dev ref. */
export function testName(test: { id: number; title: string; engine: string; dev_ref: string }) {
  return `#${test.id} ${test.title || `${test.engine} ${test.dev_ref}`}`;
}

const STATE_TONES: Record<WorkerState, string> = {
  playing: "bg-green-500/15 text-green-700 dark:text-green-300",
  idle: "bg-muted text-muted-foreground",
  offline: "bg-muted text-muted-foreground",
};
const STATE_LABELS: Record<WorkerState, string> = {
  playing: "Playing",
  idle: "Idle",
  offline: "Offline",
};

export function WorkerStateBadge({ state }: { state: WorkerState }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs font-medium",
        STATE_TONES[state],
      )}
      data-testid="worker-state"
    >
      {state === "playing" && <span className="size-1.5 animate-pulse rounded-full bg-green-500" />}
      {STATE_LABELS[state]}
    </span>
  );
}

/**
 * That a worker is disabled, with who disabled it and why: in full, or on hover.
 */
export function DisabledBadge({
  disabled,
  full = false,
  className,
}: {
  disabled: WorkerDisabled;
  full?: boolean;
  className?: string;
}) {
  const label = disabledLabel(disabled);
  return (
    <span
      title={label}
      className={cn(
        "inline-block max-w-72 truncate rounded bg-red-500/15 px-1.5 py-0.5 align-middle text-xs font-medium text-red-700 dark:text-red-300",
        className,
      )}
      data-testid="worker-disabled"
    >
      {full ? (
        label
      ) : (
        <>
          Disabled<span className="sr-only">{` by ${disabled.by}: ${disabled.reason}`}</span>
        </>
      )}
    </span>
  );
}

/** A worker's problems, each as a badge. */
export function ProblemBadges({
  worker,
  className,
}: {
  worker: Pick<WorkerRow, "problems" | "block_count">;
  className?: string;
}) {
  if (worker.problems.length === 0) return null;
  return (
    <div className={cn("flex flex-wrap gap-1", className)}>
      {worker.problems.map((problem) => (
        <span
          key={problem}
          title={PROBLEM_HINTS[problem]}
          className={cn(
            "rounded px-1.5 py-0.5 text-xs font-medium whitespace-nowrap",
            SEVERE_PROBLEMS.has(problem)
              ? "bg-red-500/15 text-red-700 dark:text-red-300"
              : "bg-amber-500/15 text-amber-700 dark:text-amber-300",
          )}
          data-testid="worker-problem"
        >
          {problemLabel(problem, worker.block_count)}
        </span>
      ))}
    </div>
  );
}

/** How long ago, such as `4s ago`, `12 min ago` or `3 days ago`. */
export function sinceLabel(iso: string, now: number = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours} h ago`;
  return `${Math.round(hours / 24)} days ago`;
}
