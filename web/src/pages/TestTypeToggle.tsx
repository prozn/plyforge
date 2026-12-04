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
    <div className="bg-muted inline-flex w-fit rounded-lg p-0.5">
      {TEST_TYPES.map((option) => (
        <button
          key={option.type}
          type="button"
          aria-pressed={value === option.type}
          onClick={() => onChange(option.type)}
          className={cn(
            "rounded-md px-3 py-1 text-sm",
            value === option.type
              ? "bg-background shadow-xs"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
