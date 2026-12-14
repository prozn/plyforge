import type { TestType } from "@/api/generated/model";
import { cn } from "@/lib/utils";

const TEST_TYPES: { type: TestType; label: string }[] = [
  { type: "fixed_games", label: "Fixed-games" },
  { type: "sprt", label: "SPRT" },
  { type: "spsa", label: "SPSA" },
];

/**
 * A choice of test type, for the New test form and for the defaults, which each type
 * has its own of.
 */
export function TestTypeToggle({
  value,
  onChange,
}: {
  value: TestType;
  onChange: (type: TestType) => void;
}) {
  return (
    <div className="border-input bg-card inline-flex w-fit rounded-md border p-0.5">
      {TEST_TYPES.map((option) => (
        <button
          key={option.type}
          type="button"
          aria-pressed={value === option.type}
          onClick={() => onChange(option.type)}
          className={cn(
            "rounded-sm px-3 py-1 text-sm font-medium",
            value === option.type
              ? "bg-brand-soft text-brand-tint"
              : "text-muted-foreground hover:text-foreground hover:bg-muted",
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
