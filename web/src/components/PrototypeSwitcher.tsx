// PROTOTYPE: a floating bar that cycles ?variant= and picks ?data=. Throwaway; never ships.
import { useEffect, useState } from "react";

export function useUrlChoice<T extends string>(name: string, choices: readonly T[], first: T) {
  const read = () =>
    choices.find((c) => c === new URLSearchParams(window.location.search).get(name)) ?? first;
  const [value, setValue] = useState<T>(read);
  const choose = (next: T) => {
    const url = new URL(window.location.href);
    url.searchParams.set(name, next);
    window.history.replaceState(window.history.state, "", url);
    setValue(next);
  };
  return [value, choose] as const;
}

export function PrototypeSwitcher<V extends string, D extends string>({
  variants,
  variant,
  onVariant,
  data,
  current,
  onData,
}: {
  variants: readonly { key: V; name: string }[];
  variant: V;
  onVariant: (key: V) => void;
  data: readonly D[];
  current: D;
  onData: (key: D) => void;
}) {
  const index = variants.findIndex(({ key }) => key === variant);
  const go = (step: number) => {
    const next = variants[(index + step + variants.length) % variants.length];
    if (next) onVariant(next.key);
  };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target;
      if (target instanceof HTMLElement && target.closest("input, textarea, select")) return;
      if (event.key === "ArrowLeft") go(-1);
      if (event.key === "ArrowRight") go(1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  if (!import.meta.env.DEV) return null;
  return (
    <div className="fixed bottom-4 left-1/2 z-50 flex w-max max-w-[95vw] -translate-x-1/2 flex-wrap items-center justify-center gap-x-4 gap-y-1 rounded-3xl bg-black px-4 py-2 text-sm text-white shadow-lg ring-2 ring-yellow-400">
      <span className="flex items-center gap-3">
        <button type="button" onClick={() => go(-1)} aria-label="Previous variant">
          ←
        </button>
        <span className="font-medium">
          {variant} ({variants[index]?.name})
        </span>
        <button type="button" onClick={() => go(1)} aria-label="Next variant">
          →
        </button>
      </span>
      <span className="flex items-center gap-2 text-xs">
        Sample data:
        {data.map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => onData(key)}
            className={key === current ? "text-yellow-400 underline" : "text-white/70"}
          >
            {key}
          </button>
        ))}
      </span>
    </div>
  );
}
