import { useState } from "react";
import { useResolveRevision } from "@/api/generated";
import { Input } from "@/components/ui/input";
import { benchNote } from "./benchLabels";
import { Field } from "./Field";

/**
 * A Revision's optional bench. It wins over the commit's `Bench:` line, which is looked up
 * once the Revision is typed, with a warning when the two differ.
 */
export function BenchField({
  label,
  name,
  engine,
  gitRef,
  fork,
  value,
  onChange,
  invalid,
}: {
  label: string;
  name: string;
  engine: string;
  gitRef: string;
  // Looked up in the viewer's fork first, as a Dev Revision or a Datagen run's is.
  fork: boolean;
  value: string;
  onChange: (bench: string) => void;
  invalid: boolean;
}) {
  const [typed, setTyped] = useState(value);
  const revision = useResolveRevision(
    engine,
    { ref: gitRef, fork },
    { query: { enabled: gitRef !== "", retry: false } },
  );
  const looked = gitRef === "" ? null : benchNote(typed, revision.data?.bench);
  const note =
    looked && revision.data?.from_fork
      ? { ...looked, text: `${looked.text} From your fork.` }
      : looked;
  return (
    <Field
      label={label}
      hint={note?.warning ? undefined : (note?.text ?? "Optional. Defaults to the commit's.")}
      warning={note?.warning ? note.text : undefined}
    >
      {(id) => (
        <Input
          id={id}
          type="number"
          step="any"
          name={name}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          onBlur={() => onChange(typed)}
          className="font-mono"
          aria-invalid={invalid}
        />
      )}
    </Field>
  );
}
