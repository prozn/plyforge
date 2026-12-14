import type * as React from "react";
import { cn } from "@/lib/utils";
import { fieldClass } from "./field";

/** A `<textarea>` styled like {@link Input}. */
function Textarea({ className, ...props }: React.ComponentProps<"textarea">) {
  return <textarea data-slot="textarea" className={cn(fieldClass, "py-2", className)} {...props} />;
}

export { Textarea };
