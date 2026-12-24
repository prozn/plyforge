import { keepPreviousData } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { useState } from "react";
import { useLiveDatagenRuns } from "@/api/events";
import { useListDatagenRuns } from "@/api/generated";
import type { DatagenRun } from "@/api/generated/model";
import { buttonVariants } from "@/components/ui/button";
import { itemLink } from "@/components/ui/link";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { count, dayLabel } from "@/lib/format";
import { cn } from "@/lib/utils";
import {
  dataSizeLabel,
  mayGenerateData,
  PAUSE_REASON_LABELS,
  progressLabel,
} from "./datagenLabels";
import { PageHeader } from "./Field";
import { Pager } from "./Pager";
import { StateBadge } from "./TestReport";
import { formatDuration } from "./testLabels";

const appRoute = getRouteApi("/_app");
const PAGE = 50;

/** Every Datagen run, newest first, live. */
export function DatagenRuns() {
  useLiveDatagenRuns();
  const { me } = appRoute.useRouteContext();
  const [offset, setOffset] = useState(0);
  // Refreshed each minute as well, since a lease running out sends no event but changes
  // the ETA.
  const page = useListDatagenRuns(
    { limit: PAGE, offset },
    { query: { placeholderData: keepPreviousData, refetchInterval: 60_000 } },
  ).data;

  return (
    <>
      <PageHeader title="Datagen">
        {me && mayGenerateData(me) && (
          <Link to="/datagen/new" className={buttonVariants()}>
            New Datagen run
          </Link>
        )}
      </PageHeader>
      {page?.total === 0 && (
        <p className="text-muted-foreground rounded-lg border border-dashed px-6 py-12 text-center text-sm">
          No Datagen runs yet. One has workers play an Engine's own self-play games and keeps the
          positions as Training data.
        </p>
      )}
      {page && page.total > 0 && (
        <>
          <Table data-testid="datagen-runs">
            <TableHeader>
              <TableRow>
                <TableHead>#</TableHead>
                <TableHead>Engine</TableHead>
                <TableHead>Revision</TableHead>
                <TableHead>Network</TableHead>
                <TableHead>State</TableHead>
                <TableHead className="text-right">Positions</TableHead>
                <TableHead className="text-right">Target</TableHead>
                <TableHead className="text-right">Done</TableHead>
                <TableHead className="text-right">Data</TableHead>
                <TableHead className="text-right">ETA</TableHead>
                <TableHead>Author</TableHead>
                <TableHead>Created</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {page.items.map((run) => (
                <Row key={run.id} run={run} />
              ))}
            </TableBody>
          </Table>
          <Pager page={page} size={PAGE} onOffset={setOffset} newestFirst />
        </>
      )}
    </>
  );
}

function Row({ run }: { run: DatagenRun }) {
  return (
    <TableRow data-testid="datagen-run-row">
      <TableCell>
        <Link
          to="/datagen/$runId"
          params={{ runId: run.id }}
          className={cn(itemLink, "font-mono text-xs font-medium")}
        >
          #{run.id}
        </Link>
      </TableCell>
      <TableCell>{run.engine}</TableCell>
      <TableCell className="max-w-48 truncate font-mono text-xs" title={run.revision.ref}>
        {run.revision.ref}
      </TableCell>
      <TableCell className="max-w-48 truncate" title={run.network?.name}>
        {run.network?.name ?? "None"}
      </TableCell>
      <TableCell>
        <StateBadge test={{ state: run.state, verdict: null }} />
        {run.pause_reason && (
          <div className="text-warning text-xs">{PAUSE_REASON_LABELS[run.pause_reason]}</div>
        )}
      </TableCell>
      <TableCell className="text-right">{count(run.positions)}</TableCell>
      <TableCell className="text-right">{count(run.target_positions)}</TableCell>
      <TableCell className="text-right">{progressLabel(run)}</TableCell>
      <TableCell className="text-right whitespace-nowrap">{dataSizeLabel(run)}</TableCell>
      <TableCell className="text-right whitespace-nowrap">
        {formatDuration(run.eta_seconds)}
      </TableCell>
      <TableCell>{run.author}</TableCell>
      <TableCell className="text-muted-foreground whitespace-nowrap">
        {dayLabel(run.created_at)}
      </TableCell>
    </TableRow>
  );
}
