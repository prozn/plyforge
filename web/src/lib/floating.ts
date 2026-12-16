/** The edges of a box on screen, in CSS pixels from the viewport's top left. */
export interface Edges {
  top: number;
  bottom: number;
  left: number;
  right: number;
}

export interface Size {
  width: number;
  height: number;
}

/** Which side of its trigger a popup opens on, when there is room. */
export type Side = "below" | "above";
/** Which of the trigger's edges the popup lines up with: its left, or its right. */
export type Align = "start" | "end";

/** The gap between a popup and its trigger, and between a popup and the screen's edge. */
const GAP = 4;

/**
 * Where a popup of `size` sits beside its `anchor`: on `side` if it fits there, on the
 * other side if only that fits, and never past the screen's left or right edge.
 */
export function place(
  anchor: Edges,
  size: Size,
  viewport: Size,
  side: Side,
  align: Align,
): { top: number; left: number } {
  const below = anchor.bottom + GAP;
  const above = anchor.top - GAP - size.height;
  const fitsBelow = below + size.height <= viewport.height;
  const fitsAbove = above >= 0;
  // The wanted side when it fits or the other side doesn't either; else the other side.
  const goBelow = side === "below" ? fitsBelow || !fitsAbove : !(fitsAbove || !fitsBelow);
  const top = goBelow ? below : above;
  const wanted = align === "start" ? anchor.left : anchor.right - size.width;
  const left = Math.max(GAP, Math.min(wanted, viewport.width - size.width - GAP));
  return { top, left };
}
