// @vitest-environment happy-dom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type RunningView, useRunningView } from "./runningView";

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;
let current: { view: RunningView; setView: (view: RunningView) => void };

function Probe() {
  const [view, setView] = useRunningView();
  current = { view, setView };
  return null;
}

function mount() {
  root = createRoot(container);
  act(() => root.render(<Probe />));
}

beforeEach(() => {
  localStorage.clear();
  container = document.createElement("div");
  document.body.append(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

describe("useRunningView", () => {
  it("defaults to panels", () => {
    mount();
    expect(current.view).toBe("panels");
  });

  it("keeps the viewer's choice across a reload", () => {
    mount();
    act(() => current.setView("table"));
    expect(current.view).toBe("table");

    act(() => root.unmount());
    mount();
    expect(current.view).toBe("table");
  });

  it("ignores a stored value it doesn't know", () => {
    localStorage.setItem("plyforge.dashboard.running", "cards");
    mount();
    expect(current.view).toBe("panels");
  });

  it("still switches, for the visit, when storage is blocked", () => {
    const blocked = {
      getItem: () => {
        throw new DOMException("blocked", "SecurityError");
      },
      setItem: () => {
        throw new DOMException("blocked", "SecurityError");
      },
    };
    vi.stubGlobal("localStorage", blocked);
    mount();
    expect(current.view).toBe("panels");
    act(() => current.setView("table"));
    expect(current.view).toBe("table");
  });
});
