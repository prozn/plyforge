import { useState } from "react";

function read<T extends string>(key: string | undefined, choices: readonly T[], fallback: T): T {
  if (key === undefined) return fallback;
  try {
    const stored = localStorage.getItem(key);
    return choices.find((choice) => choice === stored) ?? fallback;
  } catch {
    return fallback;
  }
}

/**
 * One of `choices`, kept in this browser under `key` where storage allows; `fallback`
 * until the viewer picks, or when the stored value is none of them. Without a key the
 * choice lasts until the page is left.
 */
export function useStoredChoice<T extends string>(
  key: string | undefined,
  choices: readonly T[],
  fallback: T,
): [T, (choice: T) => void] {
  const [choice, setChoice] = useState(() => read(key, choices, fallback));
  function choose(next: T) {
    setChoice(next);
    if (key === undefined) return;
    try {
      localStorage.setItem(key, next);
    } catch {
      // Storage may be blocked; the choice then lasts until the page is left.
    }
  }
  return [choice, choose];
}

// Stored as "1" and "0", as toggles always have been.
const ON_OFF = ["0", "1"] as const;

/** An on/off toggle kept in this browser, as {@link useStoredChoice} keeps a choice. */
export function useStoredToggle(key: string | undefined): [boolean, (on: boolean) => void] {
  const [value, setValue] = useStoredChoice(key, ON_OFF, "0");
  return [value === "1", (on) => setValue(on ? "1" : "0")];
}
