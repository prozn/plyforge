import { type RefObject, useEffect } from "react";

type Inside = RefObject<HTMLElement | null>;

/**
 * Closes an open popup on Escape, or on a press outside `inside` when given. A popup
 * drawn apart from its trigger passes both, so a press on either keeps it open.
 */
export function useDismiss(open: boolean, close: () => void, inside?: Inside | readonly Inside[]) {
  useEffect(() => {
    if (!open) return;
    const boxes = inside === undefined ? [] : Array.isArray(inside) ? inside : [inside];
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    const onPointer = (event: PointerEvent) => {
      const target = event.target;
      const shown = boxes.flatMap((box) => (box.current ? [box.current] : []));
      if (shown.length === 0 || !(target instanceof Node)) return;
      if (!shown.some((box) => box.contains(target))) close();
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [open, close, inside]);
}
