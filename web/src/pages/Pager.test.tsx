// @vitest-environment happy-dom
import { act, type ComponentProps } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Pager } from "./Pager";

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

function render(props: Partial<ComponentProps<typeof Pager>> = {}) {
  const all = { page: { total: 120, offset: 50 }, size: 50, onOffset: () => {}, ...props };
  act(() => root.render(<Pager {...all} />));
}

const button = (name: string) =>
  [...container.querySelectorAll("button")].find((b) => b.textContent === name);

describe("a pager", () => {
  it("shows where the page is and moves a page either way", () => {
    const onOffset = vi.fn();
    render({ onOffset });

    expect(container.textContent).toContain("51–100 of 120");
    act(() => button("Previous")?.click());
    act(() => button("Next")?.click());
    expect(onOffset.mock.calls).toEqual([[0], [100]]);
  });

  it("can't go before the first page or past the last", () => {
    render({ page: { total: 120, offset: 0 } });
    expect(button("Previous")?.disabled).toBe(true);
    expect(button("Next")?.disabled).toBe(false);

    render({ page: { total: 120, offset: 100 } });
    expect(container.textContent).toContain("101–120 of 120");
    expect(button("Next")?.disabled).toBe(true);
  });

  it("is hidden while everything fits on one page", () => {
    render({ page: { total: 50, offset: 0 } });
    expect(container.textContent).toBe("");
    render({ page: undefined });
    expect(container.textContent).toBe("");
  });

  it("says Newer and Older for a list newest first", () => {
    render({ newestFirst: true });
    expect(button("Newer")).toBeDefined();
    expect(button("Older")).toBeDefined();
  });

  it("goes back to the last page there is when the list shrinks past its page", () => {
    const onOffset = vi.fn();

    render({ page: { total: 51, offset: 100 }, onOffset });
    render({ page: { total: 50, offset: 50 }, onOffset });

    expect(onOffset.mock.calls).toEqual([[50], [0]]);
  });

  it("stays put on a page the list still reaches", () => {
    const onOffset = vi.fn();

    render({ page: { total: 120, offset: 100 }, onOffset });
    render({ page: { total: 0, offset: 0 }, onOffset });

    expect(onOffset).not.toHaveBeenCalled();
  });
});
