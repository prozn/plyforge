import { type RefObject, useEffect } from "react";

/** Closes an open popup on Escape, or on a press outside `inside` when given. */
export function useDismiss(
  open: boolean,
  close: () => void,
  inside?: RefObject<HTMLElement | null>,
) {
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    const onPointer = (event: PointerEvent) => {
      if (inside?.current && event.target instanceof Node && !inside.current.contains(event.target))
        close();
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [open, close, inside]);
}
