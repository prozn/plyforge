import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, vi } from "vitest";

// Importing this module sets up a happy-dom test file: each of its tests starts with an
// empty `container` in the document, and unmounts what it rendered and drops the globals
// it stubbed when it ends.

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

/** What {@link mount} renders into: a new one for each test. */
export let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

/** Renders `element` into the container, in place of what is there. */
export function mount(element: ReactNode) {
  act(() => root.render(element));
}

/** Empties the container, as when its component leaves the page. */
export function unmount() {
  mount(null);
}
