import { Input } from "@/components/ui/input";
import { Field } from "./Field";
import { Messages } from "./SettingLine";

/** The priority and throughput inputs of a form, named `priority` and `throughput`. */
export function SchedulingFields({
  priority,
  throughput,
  errors = {},
}: {
  priority: number;
  throughput: number;
  errors?: Record<string, string[]>;
}) {
  return (
    <>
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
            defaultValue={priority}
            aria-invalid={errors.priority !== undefined}
            className="w-28"
          />
        )}
      </Field>
      <Messages errors={errors.priority} />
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
            defaultValue={throughput}
            aria-invalid={errors.throughput !== undefined}
            className="w-28"
          />
        )}
      </Field>
      <Messages errors={errors.throughput} />
    </>
  );
}
