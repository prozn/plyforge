import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import {
  cancelTest,
  deleteTest,
  finishTest,
  getGetTestQueryKey,
  pauseTest,
  resumeTest,
  updateTest,
} from "@/api/generated";
import type { Test, TestAction, TestUpdate } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { problemMessages } from "@/lib/problems";
import { Field } from "./Field";
import { controlActions, maySetPriority } from "./testLabels";

const route = getRouteApi("/_app");

type StateAction = Exclude<TestAction, "edit" | "delete">;

const CALLS: Record<StateAction, (testId: number) => Promise<Test>> = {
  pause: pauseTest,
  resume: resumeTest,
  finish: finishTest,
  cancel: cancelTest,
};

const LABELS: Record<TestAction, string> = {
  pause: "Pause",
  resume: "Resume",
  edit: "Edit",
  finish: "Finish",
  cancel: "Cancel",
  delete: "Delete",
};

// Asked before the actions that can't be undone.
const CONFIRMATIONS: Partial<Record<TestAction, string>> = {
  finish: "Finish this test now, without a verdict? It can't be resumed.",
  cancel: "Cancel this test? It can't be resumed.",
  delete: "Delete this test and all its results? This can't be undone.",
};

/**
 * The test page header's actions that the viewer may take. Workers learn of a change at their next report,
 * within about 30 seconds; the page's event stream shows the result.
 */
export function TestActions({ test }: { test: Test }) {
  const { me } = route.useRouteContext();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [editing, setEditing] = useState(false);
  const show = (updated: Test) => {
    queryClient.setQueryData(getGetTestQueryKey(test.id), updated);
  };
  const change = useMutation({
    mutationFn: (action: StateAction) => CALLS[action](test.id),
    onSuccess: show,
  });
  const remove = useMutation({
    mutationFn: () => deleteTest(test.id),
    onSuccess: async () => {
      await navigate({ to: "/" });
      queryClient.removeQueries({ queryKey: getGetTestQueryKey(test.id) });
    },
  });
  const busy = change.isPending || remove.isPending;
  const error = change.error ?? remove.error;

  function run(action: TestAction) {
    const question = CONFIRMATIONS[action];
    if (question && !window.confirm(question)) return;
    if (action === "edit") setEditing(!editing);
    else if (action === "delete") remove.mutate();
    else change.mutate(action);
  }

  const actions = controlActions(test, me);
  if (actions.length === 0) return null;
  return (
    <div className="w-full space-y-2">
      <div className="flex flex-wrap gap-2" data-testid="test-actions">
        {actions.map((action) => (
          <Button
            key={action}
            variant="outline"
            size="sm"
            className={action === "delete" ? "text-red-600" : undefined}
            disabled={busy}
            aria-pressed={action === "edit" ? editing : undefined}
            onClick={() => run(action)}
          >
            {LABELS[action]}
          </Button>
        ))}
      </div>
      {error && (
        <p className="text-sm text-red-600" role="alert">
          {problemMessages(error).join(" ")}
        </p>
      )}
      {editing && actions.includes("edit") && (
        <SchedulingForm
          test={test}
          priority={maySetPriority(me)}
          onDone={() => setEditing(false)}
          onSaved={show}
        />
      )}
    </div>
  );
}

/**
 * Priority and throughput, the settings a live test may change. Only approvers see
 * priority, which members leave as it is.
 */
function SchedulingForm({
  test,
  priority,
  onDone,
  onSaved,
}: {
  test: Test;
  priority: boolean;
  onDone: () => void;
  onSaved: (test: Test) => void;
}) {
  const save = useMutation({
    mutationFn: (body: TestUpdate) => updateTest(test.id, body),
    onSuccess: (updated) => {
      onSaved(updated);
      onDone();
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    save.mutate({
      ...(priority && { priority: Number(form.get("priority")) }),
      throughput: Number(form.get("throughput")),
    });
  }

  return (
    <form
      onSubmit={submit}
      className="flex max-w-xl flex-wrap items-end gap-3 rounded-lg border p-3"
      aria-label="Scheduling"
    >
      {priority && (
        <Field label="Priority" hint="Workers play only the highest priority they may">
          {(id) => (
            <Input
              id={id}
              name="priority"
              type="number"
              min={-1000}
              max={1000}
              step={1}
              required
              defaultValue={test.priority}
              className="w-28"
            />
          )}
        </Field>
      )}
      <Field label="Throughput" hint="Share of threads within the priority, 100 by default">
        {(id) => (
          <Input
            id={id}
            name="throughput"
            type="number"
            min={1}
            max={10000}
            step={1}
            required
            defaultValue={test.throughput}
            className="w-28"
          />
        )}
      </Field>
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={save.isPending}>
          Save
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={onDone}>
          Close
        </Button>
      </div>
      <p className="text-muted-foreground w-full text-xs">
        Running Batches carry on; changes apply from the test's next Batch.
      </p>
      {save.error && (
        <p className="w-full text-sm text-red-600" role="alert">
          {problemMessages(save.error, { priority: "Priority", throughput: "Throughput" }).join(
            " ",
          )}
        </p>
      )}
    </form>
  );
}
