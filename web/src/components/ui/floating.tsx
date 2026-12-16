import { type ReactNode, type RefObject, useLayoutEffect, useState } from "react";
import { createPortal } from "react-dom";
import { type Align, place, type Side } from "@/lib/floating";
import { cn } from "@/lib/utils";

/**
 * A popup drawn over the whole page beside `anchor`, so a box that clips or scrolls what
 * it holds, like a table's, can't cut it off. It keeps beside the anchor as the page
 * scrolls or the popup changes size, and stays hidden until it has a place.
 */
export function Floating({
  anchor,
  ref,
  side,
  align,
  className,
  id,
  children,
}: {
  anchor: RefObject<HTMLElement | null>;
  ref: RefObject<HTMLDivElement | null>;
  side: Side;
  align: Align;
  className?: string;
  id?: string;
  children: ReactNode;
}) {
  const [at, setAt] = useState<{ top: number; left: number } | null>(null);
  useLayoutEffect(() => {
    const popup = ref.current;
    const update = () => {
      const box = anchor.current;
      if (!box || !popup) return;
      setAt(
        place(
          box.getBoundingClientRect(),
          { width: popup.offsetWidth, height: popup.offsetHeight },
          { width: document.documentElement.clientWidth, height: window.innerHeight },
          side,
          align,
        ),
      );
    };
    update();
    const resized = new ResizeObserver(update);
    if (popup) resized.observe(popup);
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    return () => {
      resized.disconnect();
      window.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
    };
  }, [anchor, ref, side, align]);
  return createPortal(
    <div
      ref={ref}
      id={id}
      className={cn("fixed z-50", className)}
      style={at ? { top: at.top, left: at.left } : { top: 0, left: 0, visibility: "hidden" }}
    >
      {children}
    </div>,
    document.body,
  );
}
