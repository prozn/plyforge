import type * as React from "react";
import { cn } from "@/lib/utils";
import { fieldClass } from "./field";

/** A native `<select>` styled like {@link Input}. */
function NativeSelect({ className, ...props }: React.ComponentProps<"select">) {
  return (
    <select
      data-slot="native-select"
      className={cn(fieldClass, "flex h-9 py-1", className)}
      {...props}
    />
  );
}

export { NativeSelect };
