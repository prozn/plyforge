/** A small grey label beside a name, such as Default or File missing. */
export function Badge({ children }: { children: string }) {
  return (
    <span className="bg-muted text-muted-foreground rounded px-1.5 py-0.5 text-xs">{children}</span>
  );
}
