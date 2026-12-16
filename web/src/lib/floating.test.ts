import { describe, expect, it } from "vitest";
import { place } from "./floating";

const viewport = { width: 400, height: 300 };
const size = { width: 100, height: 60 };
// A trigger 20px tall, from x 200 to 240, with its top at y 100.
const anchor = { top: 100, bottom: 120, left: 200, right: 240 };

describe("place", () => {
  it("puts a popup below its trigger, lined up with the trigger's right edge", () => {
    expect(place(anchor, size, viewport, "below", "end")).toEqual({ top: 124, left: 140 });
  });

  it("puts a popup above its trigger, lined up with the trigger's left edge", () => {
    expect(place(anchor, size, viewport, "above", "start")).toEqual({ top: 36, left: 200 });
  });

  it("opens upward instead when there is no room below", () => {
    const low = { ...anchor, top: 260, bottom: 280 };
    expect(place(low, size, viewport, "below", "end").top).toBe(196);
  });

  it("opens downward instead when there is no room above", () => {
    const high = { ...anchor, top: 10, bottom: 30 };
    expect(place(high, size, viewport, "above", "start").top).toBe(34);
  });

  it("stays below when there is room on neither side", () => {
    const tall = { width: 100, height: 200 };
    expect(place(anchor, tall, viewport, "below", "end").top).toBe(124);
  });

  it("keeps the popup inside the screen's left and right edges", () => {
    const nearLeft = { ...anchor, left: 10, right: 30 };
    expect(place(nearLeft, size, viewport, "below", "end").left).toBe(4);
    const nearRight = { ...anchor, left: 350, right: 370 };
    expect(place(nearRight, size, viewport, "above", "start").left).toBe(296);
  });
});
