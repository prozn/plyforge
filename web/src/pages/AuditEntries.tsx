import type { AuditEntry, AuditPage } from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { ACTION_LABELS, actorLabel, entryDetail } from "./auditLabels";

function dateTime(iso: string): string {
  return new Date(iso).toLocaleString();
}

/** Audit entries, newest first; with `subjects`, each one's subject as well. */
export function AuditTable({ entries, subjects }: { entries: AuditEntry[]; subjects?: boolean }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>When</TableHead>
          <TableHead>Who</TableHead>
          <TableHead>What</TableHead>
          {subjects && <TableHead>Of</TableHead>}
          <TableHead>Detail</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {entries.map((entry) => (
          <TableRow key={entry.id} data-testid="audit-entry">
            <TableCell className="whitespace-nowrap tabular-nums">{dateTime(entry.at)}</TableCell>
            <TableCell className={entry.actor === null ? "text-muted-foreground" : undefined}>
              {actorLabel(entry)}
            </TableCell>
            <TableCell className="whitespace-nowrap">{ACTION_LABELS[entry.action]}</TableCell>
            {subjects && <TableCell>{entry.subject_label ?? "–"}</TableCell>}
            <TableCell className="text-muted-foreground whitespace-normal">
              {entryDetail(entry)}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** Newer and Older buttons for a page of entries `size` long, once there is more than one. */
export function AuditPager({
  page,
  size,
  onOffset,
}: {
  page: AuditPage | undefined;
  size: number;
  onOffset: (offset: number) => void;
}) {
  if (!page || page.total <= size) return null;
  const { offset } = page;
  const last = Math.min(offset + size, page.total);
  return (
    <div className="mt-3 flex items-center justify-end gap-2 text-sm">
      <span className="text-muted-foreground tabular-nums">
        {offset + 1}–{last} of {page.total}
      </span>
      <Button
        variant="outline"
        size="sm"
        disabled={offset === 0}
        onClick={() => onOffset(Math.max(0, offset - size))}
      >
        Newer
      </Button>
      <Button
        variant="outline"
        size="sm"
        disabled={last >= page.total}
        onClick={() => onOffset(offset + size)}
      >
        Older
      </Button>
    </div>
  );
}
