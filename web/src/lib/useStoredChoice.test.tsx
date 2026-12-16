// @vitest-environment happy-dom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useStoredChoice } from "./useStoredChoice";

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const KEY = "plyforge.test.view";
const VIEWS = ["panels", "table"] as const;
type View = (typeof VIEWS)[number];

let container: HTMLDivElement;
let root: Root;
let current: { view: View; setView: (view: View) => void };

function Probe({ storageKey }: { storageKey: string | undefined }) {
  const [view, setView] = useStoredChoice(storageKey, VIEWS, "panels");
  current = { view, setView };
  return null;
}

function mount(storageKey: string | undefined) {
  root = createRoot(container);
  act(() => root.render(<Probe storageKey={storageKey} />));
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

describe("useStoredChoice", () => {
  it("starts at the fallback", () => {
    mount(KEY);
    expect(current.view).toBe("panels");
  });

  it("keeps the viewer's choice across a reload", () => {
    mount(KEY);
    act(() => current.setView("table"));
    expect(current.view).toBe("table");

    act(() => root.unmount());
    mount(KEY);
    expect(current.view).toBe("table");
  });

  it("ignores a stored value it doesn't know", () => {
    localStorage.setItem(KEY, "cards");
    mount(KEY);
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
    mount(KEY);
    expect(current.view).toBe("panels");
    act(() => current.setView("table"));
    expect(current.view).toBe("table");
  });

  it("stores nothing without a key, as for a signed-out viewer", () => {
    mount(undefined);
    act(() => current.setView("table"));
    expect(current.view).toBe("table");
    expect(localStorage.length).toBe(0);
  });
});
