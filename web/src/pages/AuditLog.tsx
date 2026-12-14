import { keepPreviousData } from "@tanstack/react-query";
import { useState } from "react";
import { useListAuditEntries } from "@/api/generated";
import { AuditAction, AuditSubject, type ListAuditEntriesParams } from "@/api/generated/model";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { AuditTable } from "./AuditEntries";
import { ACTION_LABELS, SUBJECT_LABELS } from "./auditLabels";
import { Field, PageHeader } from "./Field";
import { Pager } from "./Pager";

const PAGE = 50;

const ACTIONS = Object.values(AuditAction);
const SUBJECTS = Object.values(AuditSubject);

/** Who changed what across the instance: for approvers and admins. */
export function AuditLog() {
  const [action, setAction] = useState<AuditAction | "">("");
  const [subject, setSubject] = useState<AuditSubject | "">("");
  const [actor, setActor] = useState("");
  const [offset, setOffset] = useState(0);
  const params: ListAuditEntriesParams = {
    limit: PAGE,
    offset,
    ...(action && { action: [action] }),
    ...(subject && { subject_type: subject }),
    ...(actor.trim() && { actor: actor.trim() }),
  };
  const page = useListAuditEntries(params, { query: { placeholderData: keepPreviousData } }).data;

  return (
    <>
      <PageHeader title="Audit log" />
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <Field label="Of">
          {(id) => (
            <NativeSelect
              id={id}
              value={subject}
              onChange={(event) => {
                setSubject(SUBJECTS.find((s) => s === event.target.value) ?? "");
                setOffset(0);
              }}
            >
              <option value="">Everything</option>
              {SUBJECTS.map((value) => (
                <option key={value} value={value}>
                  {SUBJECT_LABELS[value]}
                </option>
              ))}
            </NativeSelect>
          )}
        </Field>
        <Field label="What">
          {(id) => (
            <NativeSelect
              id={id}
              value={action}
              onChange={(event) => {
                setAction(ACTIONS.find((a) => a === event.target.value) ?? "");
                setOffset(0);
              }}
            >
              <option value="">Any change</option>
              {ACTIONS.map((value) => (
                <option key={value} value={value}>
                  {ACTION_LABELS[value]}
                </option>
              ))}
            </NativeSelect>
          )}
        </Field>
        <Field label="Who">
          {(id) => (
            <Input
              id={id}
              placeholder="Username"
              value={actor}
              onChange={(event) => {
                setActor(event.target.value);
                setOffset(0);
              }}
            />
          )}
        </Field>
      </div>
      {page && page.total === 0 ? (
        <p className="text-muted-foreground text-sm">Nothing matches.</p>
      ) : (
        <div className="bg-card rounded-lg border">
          <AuditTable entries={page?.items ?? []} subjects />
        </div>
      )}
      <Pager page={page} size={PAGE} onOffset={setOffset} newestFirst />
    </>
  );
}
