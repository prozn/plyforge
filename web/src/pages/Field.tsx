import { type ReactNode, useId } from "react";
import { Label } from "@/components/ui/label";

/**
 * A labelled form control. `children` gets the id the label points at. A `warning`
 * shows in place of the hint.
 */
export function Field({
  label,
  hint,
  warning,
  children,
}: {
  label: string;
  hint?: string;
  warning?: string;
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="grid gap-2">
      <Label htmlFor={id}>{label}</Label>
      {children(id)}
      {warning ? (
        <p className="text-xs text-warning" role="status">
          {warning}
        </p>
      ) : (
        hint && <p className="text-muted-foreground text-xs">{hint}</p>
      )}
    </div>
  );
}

export function PageHeader({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="mb-6 flex items-center gap-4">
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      <div className="ml-auto flex items-center gap-2">{children}</div>
    </div>
  );
}

export function shortSha(sha: string): string {
  return sha.slice(0, 8);
}
