// PROTOTYPE: a floating bar that cycles a page's ?variant=. Throwaway; never ships.
import { useNavigate } from "@tanstack/react-router";
import { useEffect } from "react";

export function PrototypeSwitcher({
  variants,
  current,
}: {
  variants: Record<string, string>;
  current: string;
}) {
  const navigate = useNavigate();
  const keys = Object.keys(variants);
  const go = (step: number) => {
    const index = (keys.indexOf(current) + step + keys.length) % keys.length;
    void navigate({ to: ".", search: { variant: keys[index] }, replace: true });
  };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.closest("input, textarea, select") || target.isContentEditable)
      ) {
        return;
      }
      if (event.key === "ArrowLeft") go(-1);
      if (event.key === "ArrowRight") go(1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  if (!import.meta.env.DEV) return null;
  return (
    <div className="fixed bottom-4 left-1/2 z-50 flex -translate-x-1/2 items-center gap-3 rounded-full bg-black px-4 py-2 text-sm text-white shadow-lg ring-2 ring-yellow-400">
      <button type="button" onClick={() => go(-1)} aria-label="Previous variant">
        ←
      </button>
      <span className="font-medium">
        {current} ({variants[current]})
      </span>
      <button type="button" onClick={() => go(1)} aria-label="Next variant">
        →
      </button>
    </div>
  );
}
