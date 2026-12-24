import { keepPreviousData, type UseQueryOptions, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { AuditPage, ListTestAuditEntriesParams } from "@/api/generated/model";
import { AuditTable } from "./AuditEntries";
import { Pager } from "./Pager";

const PAGE = 25;

/** Who did what to a test or Datagen run, and when. Collapsed until opened, and fetched
 * only then, a page at a time by `entries`. */
export function History<E>({
  of,
  entries,
  testId,
}: {
  of: string;
  entries: (params: ListTestAuditEntriesParams) => UseQueryOptions<AuditPage, E>;
  testId: string;
}) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const page = useQuery({
    ...entries({ limit: PAGE, offset }),
    enabled: open,
    placeholderData: keepPreviousData,
  }).data;
  return (
    <details
      className="bg-card group min-w-0 rounded-lg border"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
      data-testid={testId}
    >
      <summary
        className="cursor-pointer px-3 py-2 select-none group-open:border-b"
        title={`Who did what to this ${of}, newest first`}
      >
        <h2 className="inline text-sm font-semibold">History</h2>
      </summary>
      <div className="p-3">
        <AuditTable entries={page?.items ?? []} />
        <Pager page={page} size={PAGE} onOffset={setOffset} newestFirst />
      </div>
    </details>
  );
}
