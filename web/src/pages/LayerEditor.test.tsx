// @vitest-environment happy-dom
import { act, type ComponentProps } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiProblem } from "@/api/fetcher";
import { engineInherited, layerRows } from "./defaultsLayers";
import { LayerEditor } from "./LayerEditor";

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

type Props = ComponentProps<typeof LayerEditor>;

const instance = { tc: "10+0.1", games: 20000, threads: 1 };

function render(props: Partial<Props> = {}) {
  const all: Props = {
    kind: "engine",
    rows: layerRows("engine", "fixed_games"),
    saved: { tc: "60+0.6" },
    own: { source: "engine", label: "Stockfish" },
    inherited: (path) => engineInherited(path, instance, "default"),
    profiles: ["default", "tune"],
    books: [],
    access: { editable: true, locked: new Set() },
    onSave: () => {},
    saving: false,
    error: null,
    ...props,
  };
  act(() => root.render(<LayerEditor {...all} />));
}

const line = (path: string) => container.querySelector(`[data-testid="layer-setting-${path}"]`);
const tagOf = (path: string) => line(path)?.querySelector('[data-testid="source-tag"]');
const button = (name: string) =>
  [...container.querySelectorAll("button")].find(
    (b) => b.getAttribute("aria-label") === name || b.textContent === name,
  );

describe("a defaults layer editor", () => {
  it("tags its own values with its name and inherited ones with their source", () => {
    render();
    expect(line("tc")?.textContent).toContain("60+0.6");
    expect(tagOf("tc")?.textContent).toBe("Stockfish");
    expect(line("games")?.textContent).toContain("20000");
    expect(tagOf("games")?.textContent).toBe("Instance");
    expect(tagOf("base.threads")?.textContent).toBe("Instance");
    expect(tagOf("dev.profile")?.textContent).toBe("Default Build profile");
  });

  it("clears a value so the layer below passes through, and saves the layer without it", () => {
    const onSave = vi.fn();
    render({ onSave });
    act(() => button("Clear Time control")?.click());
    expect(line("tc")?.textContent).toContain("10+0.1");
    expect(tagOf("tc")?.textContent).toBe("Instance");
    act(() => button("Save")?.click());
    expect(onSave).toHaveBeenCalledWith({});
  });

  it("offers Save only once something changed, and Discard puts it back", () => {
    render();
    expect(button("Save")).toBeUndefined();
    act(() => button("Clear Time control")?.click());
    act(() => button("Discard")?.click());
    expect(tagOf("tc")?.textContent).toBe("Stockfish");
    expect(button("Save")).toBeUndefined();
  });

  it("can't clear the instance's defaults, which give every setting", () => {
    render({
      kind: "instance",
      rows: layerRows("instance", "fixed_games"),
      saved: { tc: "10+0.1" },
      own: { source: "instance", label: "Instance" },
      inherited: () => undefined,
    });
    expect(button("Clear Time control")).toBeUndefined();
  });

  it("is read-only for those who may not edit it", () => {
    render({ access: { editable: false, locked: new Set() } });
    expect(button("Time control: 60+0.6. Change")).toBeUndefined();
    expect(button("Clear Time control")).toBeUndefined();
  });

  it("shows locked settings, such as a member's throughput, without letting them change", () => {
    render({
      saved: { tc: "60+0.6", throughput: 300 },
      access: { editable: true, locked: new Set(["throughput"]) },
    });
    expect(line("throughput")?.textContent).toContain("300");
    expect(button("Throughput: 300. Change")).toBeUndefined();
    expect(button("Clear Throughput")).toBeUndefined();
    // The rest stays editable.
    expect(button("Time control: 60+0.6. Change")).toBeDefined();
  });

  it("shows a save's messages beside the setting they name", () => {
    const error = new ApiProblem({
      type: "validation",
      title: "Invalid",
      status: 422,
      errors: [
        { loc: ["body", "base", "profile"], msg: "There is no Build profile called x.", type: "x" },
      ],
    });
    render({ error });
    expect(line("base.profile")?.querySelector('[role="alert"]')?.textContent).toBe(
      "There is no Build profile called x.",
    );
  });
});
