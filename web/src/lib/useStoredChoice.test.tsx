// @vitest-environment happy-dom
import { act } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { mount, unmount } from "@/testing/dom";
import { useStoredChoice } from "./useStoredChoice";

const KEY = "plyforge.test.view";
const VIEWS = ["panels", "table"] as const;
type View = (typeof VIEWS)[number];

let current: { view: View; setView: (view: View) => void };

function Probe({ storageKey }: { storageKey: string | undefined }) {
  const [view, setView] = useStoredChoice(storageKey, VIEWS, "panels");
  current = { view, setView };
  return null;
}

function show(storageKey: string | undefined) {
  mount(<Probe storageKey={storageKey} />);
}

beforeEach(() => {
  localStorage.clear();
});

describe("useStoredChoice", () => {
  it("starts at the fallback", () => {
    show(KEY);
    expect(current.view).toBe("panels");
  });

  it("keeps the viewer's choice across a reload", () => {
    show(KEY);
    act(() => current.setView("table"));
    expect(current.view).toBe("table");

    unmount();
    show(KEY);
    expect(current.view).toBe("table");
  });

  it("ignores a stored value it doesn't know", () => {
    localStorage.setItem(KEY, "cards");
    show(KEY);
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
    show(KEY);
    expect(current.view).toBe("panels");
    act(() => current.setView("table"));
    expect(current.view).toBe("table");
  });

  it("stores nothing without a key, as for a signed-out viewer", () => {
    show(undefined);
    act(() => current.setView("table"));
    expect(current.view).toBe("table");
    expect(localStorage.length).toBe(0);
  });
});
