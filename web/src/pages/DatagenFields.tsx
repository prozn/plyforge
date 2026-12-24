import { Input } from "@/components/ui/input";
import { count } from "@/lib/format";
import { parsePositions } from "./datagenLabels";
import { Field } from "./Field";
import { Messages } from "./SettingLine";

/** A Datagen run's target as typed, such as `500M`, which {@link parsePositions} reads.
 * Shows what it comes to beside `hint`. */
export function TargetField({
  value,
  onChange,
  hint,
  errors,
}: {
  value: string;
  onChange: (typed: string) => void;
  hint: string;
  errors: string[] | undefined;
}) {
  const positions = parsePositions(value);
  return (
    <>
      <Field
        label="Target positions"
        hint={
          positions === null ? `Such as 500M or 1.5B. ${hint}` : `${count(positions)} positions.`
        }
        {...(value.trim() !== "" &&
          positions === null && { warning: "Type a number, such as 500M or 2,000,000." })}
      >
        {(id) => (
          <Input
            id={id}
            required
            value={value}
            onChange={(event) => onChange(event.target.value)}
            aria-invalid={errors !== undefined}
          />
        )}
      </Field>
      <Messages errors={errors} />
    </>
  );
}

/** The extra arguments of a Datagen run, in a form's `extra_args`, starting as `value`. */
export function ExtraArgsField({
  value,
  hint,
  errors,
}: {
  value: string;
  hint: string;
  errors: string[] | undefined;
}) {
  return (
    <>
      <Field label="Extra arguments" hint={hint}>
        {(id) => (
          <Input
            id={id}
            name="extra_args"
            defaultValue={value}
            className="font-mono"
            aria-invalid={errors !== undefined}
          />
        )}
      </Field>
      <Messages errors={errors} />
    </>
  );
}
