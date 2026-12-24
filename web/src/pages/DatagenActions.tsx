import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import {
  cancelDatagenRun,
  deleteTrainingData,
  finishDatagenRun,
  getGetDatagenRunQueryKey,
  pauseDatagenRun,
  resumeDatagenRun,
  updateDatagenRun,
} from "@/api/generated";
import type { DatagenAction, DatagenRun, DatagenRunUpdate, User } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { count } from "@/lib/format";
import { problemMessages } from "@/lib/problems";
import { ActionBar } from "./ActionBar";
import { ExtraArgsField, TargetField } from "./DatagenFields";
import { datagenActions, mayGenerateData, parsePositions } from "./datagenLabels";
import { fieldErrors } from "./newTestForm";
import { SchedulingFields } from "./SchedulingFields";
import { Messages } from "./SettingLine";
import { moderates } from "./testLabels";

type CallAction = Exclude<DatagenAction, "edit">;

const CALLS: Record<CallAction, (runId: number) => Promise<DatagenRun>> = {
  pause: pauseDatagenRun,
  resume: resumeDatagenRun,
  finish: finishDatagenRun,
  cancel: cancelDatagenRun,
  delete_training_data: deleteTrainingData,
};

// Asked before the actions that can't be undone.
const CONFIRMATIONS: Partial<Record<DatagenAction, string>> = {
  finish:
    "Finish this Datagen run now, short of its target? Chunks being played still count. It can't be resumed.",
  cancel:
    "Cancel this Datagen run? Chunks being played are dropped, and its Training data so far is kept. It can't be resumed.",
  delete_training_data:
    "Delete this Datagen run's Training data? Its settings, counts and History stay, but nobody can download the data again, and any Chunks still being played are dropped. This can't be undone.",
};

/**
 * The run page header's actions that the viewer may take. Workers learn of a change at
 * their next report or Chunk; the page's event stream shows the result.
 */
export function DatagenActions({ run, me }: { run: DatagenRun; me: User }) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const show = (updated: DatagenRun) => {
    queryClient.setQueryData<DatagenRun>(getGetDatagenRunQueryKey(run.id), updated);
  };
  const change = useMutation({
    mutationFn: (action: CallAction) => CALLS[action](run.id),
    onSuccess: show,
  });

  function take(action: DatagenAction) {
    const question = CONFIRMATIONS[action];
    if (question && !window.confirm(question)) return;
    if (action === "edit") setEditing(!editing);
    else change.mutate(action);
  }

  const actions = datagenActions(run, me);
  if (actions.length === 0) return null;
  return (
    <div className="w-full space-y-2">
      <ActionBar
        actions={actions}
        editing={editing}
        busy={change.isPending}
        onAction={take}
        testId="datagen-actions"
      />
      {change.error && (
        <p className="text-negative text-sm" role="alert">
          {problemMessages(change.error).join(" ")}
        </p>
      )}
      {editing && actions.includes("edit") && (
        <EditForm
          run={run}
          scheduling={moderates(me)}
          raising={mayGenerateData(me)}
          onDone={() => setEditing(false)}
          onSaved={show}
        />
      )}
    </div>
  );
}

const FIELDS = ["target_positions", "extra_args", "priority", "throughput"];

/** The settings a run may change until it ends; its priority and throughput only with
 * `scheduling`, for approvers, and a higher target only with `raising`, for those with the
 * datagen permission. */
function EditForm({
  run,
  scheduling,
  raising,
  onDone,
  onSaved,
}: {
  run: DatagenRun;
  scheduling: boolean;
  raising: boolean;
  onDone: () => void;
  onSaved: (run: DatagenRun) => void;
}) {
  const [target, setTarget] = useState(count(run.target_positions));
  const targetPositions = parsePositions(target);
  const save = useMutation({
    mutationFn: (body: DatagenRunUpdate) => updateDatagenRun(run.id, body),
    onSuccess: (updated) => {
      onSaved(updated);
      onDone();
    },
  });
  const problems = fieldErrors(save.error);
  const elsewhere = Object.entries(problems.fields)
    .filter(([field]) => !FIELDS.includes(field))
    .flatMap(([, messages]) => messages);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (targetPositions === null) return;
    const form = new FormData(event.currentTarget);
    save.mutate({
      target_positions: targetPositions,
      extra_args: String(form.get("extra_args")).trim(),
      ...(scheduling && {
        priority: Number(form.get("priority")),
        throughput: Number(form.get("throughput")),
      }),
    });
  }

  return (
    <form
      onSubmit={submit}
      className="bg-card grid max-w-xl gap-3 rounded-lg border p-3"
      aria-label="Edit Datagen run"
    >
      <TargetField
        value={target}
        onChange={setTarget}
        hint="The run finishes once it has this many."
        errors={problems.fields.target_positions}
      />
      {!raising && (
        <p className="text-muted-foreground text-xs">
          Raising it needs the datagen permission, which an admin can grant.
        </p>
      )}
      {targetPositions !== null && targetPositions <= run.positions && (
        <p className="text-warning text-xs" role="status">
          The run already has {count(run.positions)} positions, so saving finishes it.
        </p>
      )}
      <ExtraArgsField
        value={run.extra_args}
        hint="For the Engine's datagen command."
        errors={problems.fields.extra_args}
      />
      {scheduling && (
        <SchedulingFields
          priority={run.priority}
          throughput={run.throughput}
          errors={problems.fields}
        />
      )}
      <Messages errors={[...problems.rest, ...elsewhere]} />
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={save.isPending}>
          Save
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={onDone}>
          Close
        </Button>
      </div>
      <p className="text-muted-foreground text-xs">
        Running Batches carry on; changes apply from the run's next Batch.
      </p>
    </form>
  );
}
