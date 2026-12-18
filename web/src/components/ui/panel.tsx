import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** A titled card with a small heading bar. A `hint` explaining it shows as the title's
 * tooltip, and an `action`, such as a button that adds to it, sits at the bar's right. A
 * `flush` body runs its content to the card's edges, for rows that bring their own
 * padding. */
export function Panel({
  title,
  hint,
  action,
  flush = false,
  className,
  children,
}: {
  title: ReactNode;
  hint?: string;
  action?: ReactNode;
  flush?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={cn("bg-card min-w-0 rounded-lg border", className)}>
      <div className="flex items-center justify-between gap-3 border-b px-3 py-2">
        <h2 className={cn("text-sm font-semibold", hint && "cursor-help")} title={hint}>
          {title}
        </h2>
        {action && <div className="-my-1 shrink-0">{action}</div>}
      </div>
      <div className={cn(!flush && "p-3")}>{children}</div>
    </section>
  );
}

/** A Panel heading's title with a count after it, such as "Networks · 3". */
export function CountedTitle({ label, count }: { label: string; count: ReactNode }) {
  return (
    <>
      {label}
      <span className="text-muted-foreground font-normal"> · {count}</span>
    </>
  );
}
