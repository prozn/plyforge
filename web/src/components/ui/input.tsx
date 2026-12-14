import type * as React from "react";
import { cn } from "@/lib/utils";
import { fieldClass } from "./field";

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        fieldClass,
        "flex h-9 py-1 transition-[color,box-shadow] disabled:pointer-events-none",
        className,
      )}
      {...props}
    />
  );
}

export { Input };
