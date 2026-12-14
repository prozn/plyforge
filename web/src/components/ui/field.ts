// What every form field shares: its surface, border, text size and focus ring.
// Input, NativeSelect and Textarea each add only their own height and padding.
export const fieldClass = [
  "border-input bg-card w-full min-w-0 rounded-md border px-3 text-base outline-none md:text-sm",
  "placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-50",
  "focus-visible:border-ring focus-visible:ring-ring/30 focus-visible:ring-[3px]",
  "aria-invalid:ring-destructive/30 aria-invalid:border-destructive",
].join(" ");
