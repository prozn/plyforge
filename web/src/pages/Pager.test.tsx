// @vitest-environment happy-dom
import { act, type ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";
import { container, mount } from "@/testing/dom";
import { Pager } from "./Pager";

function render(props: Partial<ComponentProps<typeof Pager>> = {}) {
  const all = { page: { total: 120, offset: 50 }, size: 50, onOffset: () => {}, ...props };
  mount(<Pager {...all} />);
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
