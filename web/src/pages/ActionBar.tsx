import type { DatagenAction, TestAction } from "@/api/generated/model";
import { Button } from "@/components/ui/button";

export const WORK_ACTION_LABELS: Record<TestAction | DatagenAction, string> = {
  pause: "Pause",
  resume: "Resume",
  edit: "Edit",
  finish: "Finish",
  cancel: "Cancel",
  delete: "Delete",
  delete_training_data: "Delete Training data",
};

const DELETIONS: (TestAction | DatagenAction)[] = ["delete", "delete_training_data"];

/** The buttons in the header of a test's or Datagen run's page; Edit is pressed while its
 * form is open. */
export function ActionBar<A extends TestAction | DatagenAction>({
  actions,
  editing,
  busy,
  onAction,
  testId,
}: {
  actions: A[];
  editing: boolean;
  busy: boolean;
  onAction: (action: A) => void;
  testId: string;
}) {
  return (
    <div className="flex flex-wrap gap-2" data-testid={testId}>
      {actions.map((action) => (
        <Button
          key={action}
          variant="outline"
          size="sm"
          className={DELETIONS.includes(action) ? "text-negative" : undefined}
          disabled={busy}
          aria-pressed={action === "edit" ? editing : undefined}
          onClick={() => onAction(action)}
        >
          {WORK_ACTION_LABELS[action]}
        </Button>
      ))}
    </div>
  );
}
