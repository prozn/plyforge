import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** A titled card with a small heading bar. A `hint` explaining it shows as the title's
 * tooltip. */
export function Panel({
  title,
  hint,
  children,
}: {
  title: ReactNode;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <section className="bg-card min-w-0 rounded-lg border">
      <div className="border-b px-3 py-2">
        <h2 className={cn("text-sm font-semibold", hint && "cursor-help")} title={hint}>
          {title}
        </h2>
      </div>
      <div className="p-3">{children}</div>
    </section>
  );
}
