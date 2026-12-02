import { Input } from "@/components/ui/input";
import { Field } from "./Field";

/**
 * A private repo's read credential. It is write-only: the page never shows a saved one.
 * When the instance couldn't verify it as read-only, `confirming` warns before saving.
 */
export function CredentialFields({
  value,
  onChange,
  confirming,
  hint,
}: {
  value: string;
  onChange: (value: string) => void;
  confirming: boolean;
  hint: string;
}) {
  return (
    <Field
      label="Read credential"
      hint={hint}
      warning={
        confirming
          ? "This credential couldn't be verified as read-only, and every worker receives it with its Batches. Use a read-only token if you can, or confirm to save it anyway."
          : undefined
      }
    >
      {(id) => (
        <Input
          id={id}
          type="password"
          autoComplete="off"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          className="font-mono"
        />
      )}
    </Field>
  );
}
