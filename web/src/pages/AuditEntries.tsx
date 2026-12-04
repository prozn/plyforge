import type { AuditEntry } from "@/api/generated/model";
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
