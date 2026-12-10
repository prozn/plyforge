// @vitest-environment happy-dom
import { act, type ComponentProps } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Book, SpsaParameter, TestPreview } from "@/api/generated/model";
import { SETTING_ROWS } from "./newTestForm";
import { SettingLine } from "./SettingLine";

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const preview: TestPreview = {
  settings: {
    tc: "20+0.2",
    games: 20000,
    elo0: 0,
    elo1: 2,
    elo_model: "normalized",
    alpha: 0.05,
    beta: 0.05,
    iterations: null,
    spsa_alpha: null,
    spsa_gamma: null,
    a_ratio: null,
    pairs_per_perturbation: null,
    parameters: null,
    scale_method: "base",
    syzygy: null,
    resign: null,
    draw: null,
    book: null,
    save_pgns: false,
    priority: 0,
    throughput: 100,
    dev: { ref: null, profile: "default", network: null, threads: 1, hash: 16, options: "" },
    base: { ref: "main", profile: "default", network: null, threads: 1, hash: 16, options: "" },
    reference_nps: 1_000_000,
  },
  sources: { tc: "engine", games: "instance" },
  stack: {
    tc: [
      { source: "instance", label: "Instance", value: "10+0.1", applied: true },
      { source: "engine", label: "Stockfish", value: "20+0.2", applied: true },
    ],
    games: [{ source: "instance", label: "Instance", value: 20000, applied: true }],
  },
  notices: [],
};

function row(path: string) {
  const found = SETTING_ROWS.find((r) => r.path === path);
  if (!found) throw new Error(`no setting ${path}`);
  return found;
}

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

type Props = ComponentProps<typeof SettingLine>;

function render(props: Partial<Props> & Pick<Props, "row">) {
  const all: Props = {
    editor: props.row.editor,
    label: props.row.label,
    preview,
    overrides: {},
    profiles: [],
    books: [],
    networks: [],
    editing: false,
    errors: [],
    notices: [],
    onEdit: () => {},
    onDone: () => {},
    onReset: () => {},
    ...props,
  };
  act(() => root.render(<SettingLine {...all} />));
}

const tag = () => container.querySelector('[data-testid="source-tag"]');
const button = (name: string) =>
  [...container.querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === name);

describe("a setting line", () => {
  it("tags a default with the layer it comes from and shows the whole stack on hover", () => {
    render({ row: row("tc") });
    expect(container.textContent).toContain("20+0.2");
    expect(tag()?.textContent).toBe("Stockfish");
    expect(tag()?.getAttribute("title")).toBe("Instance: 10+0.1\nStockfish: 20+0.2");
  });

  it("shows a locked setting without offering to change it, but resets a stale Override", () => {
    render({ row: row("throughput"), locked: true, overrides: { throughput: 300 } });
    expect(container.textContent).toContain("300");
    expect(button("Throughput: 300. Change")).toBeUndefined();
    expect(button("Reset Throughput")).toBeDefined();
  });

  it("explains the forms a time control takes on hover", () => {
    render({ row: row("tc") });
    const label = [...container.querySelectorAll("span")].find(
      (s) => s.textContent === "Time control",
    );
    const help = label?.getAttribute("title") ?? "";
    for (const form of ["10+0.1", "40/60", "MT=", "N=", "D="]) expect(help).toContain(form);
  });

  it("sends a time control as typed, and shows the server's refusal beside it", () => {
    const onDone = vi.fn();
    render({ row: row("tc"), editing: true, onDone });
    const input = container.querySelector("input");
    if (input === null) throw new Error("no time control field");
    act(() => {
      // React tracks a field's value, so typing sets it through the native setter.
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(
        input,
        "D=256",
      );
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    expect(onDone).toHaveBeenCalledWith("D=256");

    render({
      row: row("tc"),
      overrides: { tc: "D=256" },
      errors: ["Override: the depth must be at most 255."],
    });
    expect(container.textContent).toContain("D=256");
    expect(container.querySelector('[role="alert"]')?.textContent).toBe(
      "Override: the depth must be at most 255.",
    );
  });

  it("shows no Network for a side whose Build profile sets no network variable", () => {
    const main = "a".repeat(64);
    const next = "b".repeat(64);
    render({
      row: row("dev.network"),
      preview: {
        ...preview,
        stack: {
          "dev.network": [
            { source: "engine", label: "Stub", value: main, applied: false },
            { source: "override", label: "Override", value: next, applied: false },
          ],
        },
      },
      overrides: { "dev.network": next },
      notices: ["Dev's Build profile bundled sets no network make variable."],
    });
    expect(button("Dev Network: No Network. Change")).toBeDefined();
    expect(tag()?.getAttribute("title")).toContain("Override: bbbbbbbbbbbb (doesn't apply)");
  });

  it("shows an Override equal to the default as an Override", () => {
    render({ row: row("tc"), overrides: { tc: "20+0.2" } });
    expect(tag()?.textContent).toBe("Override");
    expect(container.textContent).toContain("(same as default)");
  });

  it("strikes through the default an Override replaces, and resets it", () => {
    const onReset = vi.fn();
    render({ row: row("tc"), overrides: { tc: "60+0.6" }, onReset });
    expect(container.querySelector(".line-through")?.textContent).toBe("20+0.2");
    act(() => button("Reset Time control")?.click());
    expect(onReset).toHaveBeenCalledOnce();
  });

  it("shows the server's messages beside the setting they name", () => {
    render({ row: row("tc"), errors: ["Override: String should match pattern."] });
    expect(container.querySelector('[role="alert"]')?.textContent).toBe(
      "Override: String should match pattern.",
    );
  });

  it("chooses an explicit no maximum with its own button", () => {
    const onDone = vi.fn();
    render({ row: row("games"), label: "Maximum games", editing: true, onDone });
    const none = [...container.querySelectorAll("button")].find(
      (b) => b.textContent === "no maximum",
    );
    act(() => none?.click());
    expect(onDone).toHaveBeenCalledWith(null);
  });

  it("keeps the edit open when focus moves from the field to no maximum, as Tab does", () => {
    const onDone = vi.fn();
    render({ row: row("games"), label: "Maximum games", editing: true, onDone });
    const field = container.querySelector("input");
    const none = [...container.querySelectorAll("button")].find(
      (b) => b.textContent === "no maximum",
    );
    act(() => field?.focus());
    act(() => none?.focus());
    expect(onDone).not.toHaveBeenCalled();
    // Leaving the editor altogether ends the edit, leaving the setting as it was.
    act(() => none?.blur());
    expect(onDone).toHaveBeenCalledWith(undefined);
  });

  it("marks, in a clone, a value that differs from the original test's", () => {
    render({ row: row("games"), changed: { was: null, test: 12 } });
    const flag = container.querySelector('[data-testid="clone-changed"]');
    expect(flag?.textContent).toBe("#12: no maximum");
    render({ row: row("games") });
    expect(container.querySelector('[data-testid="clone-changed"]')).toBeNull();
  });

  it("picks a live Book or none, and shows a clone's deleted Book as Deleted", () => {
    const book = (sha256: string, name: string, state: Book["state"]): Book => ({
      sha256,
      name,
      state,
      variant: "standard",
      format: "epd",
      positions: 3,
      size: 100,
      plies: null,
      filename: null,
      added_by: "ada",
      added_at: "2026-01-01T12:00:00Z",
      deleted_by: null,
      deleted_at: null,
      in_use_by: [],
      defaults: [],
    });
    const live = "a".repeat(64);
    const deleted = "b".repeat(64);
    const books = [
      book(live, "UHO 2024", "live"),
      book(deleted, "Old openings", "deleted"),
      book("d".repeat(64), "Lost openings", "missing"),
    ];
    const onDone = vi.fn();
    render({ row: row("book"), books, editing: true, onDone });
    const select = container.querySelector("select");
    const options = [...(select?.querySelectorAll("option:not([disabled])") ?? [])];
    expect(options.map((option) => option.textContent)).toEqual(["No Book", "UHO 2024"]);
    const pick = (value: string) =>
      act(() => {
        if (select) select.value = value;
        select?.dispatchEvent(new Event("change", { bubbles: true }));
      });
    pick(live);
    expect(onDone).toHaveBeenLastCalledWith(live);
    pick("none");
    expect(onDone).toHaveBeenLastCalledWith(null);

    render({ row: row("book"), books, overrides: { book: deleted } });
    expect(container.textContent).toContain("Old openings (Deleted)");
  });
});

describe("the parameters editor", () => {
  const futility: SpsaParameter = {
    name: "Futility",
    kind: "float",
    start: 50,
    min: 0,
    max: 100,
    c_end: 2,
    r_end: 0.25,
  };
  const field = () => container.querySelector("textarea");
  // React tracks a field's value, so typing sets it through the native setter.
  const type = (text: string) =>
    act(() => {
      const textarea = field();
      if (textarea === null) throw new Error("no parameters field");
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(
        textarea,
        text,
      );
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
    });
  const press = (key: string, init: KeyboardEventInit = {}) =>
    act(() => {
      field()?.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, ...init }));
    });
  const edit = (onDone: Props["onDone"], overrides: Props["overrides"] = {}) =>
    render({ row: row("parameters"), editing: true, overrides, onDone });

  it("opens on the parameters one per line and finishes on Ctrl+Enter", () => {
    const onDone = vi.fn();
    edit(onDone, { parameters: [futility] });
    expect(field()?.value).toBe("Futility, float, 50, 0, 100, 2, 0.25");
    type("Futility, float, 50, 0, 100, 2, 0.25\nDepth, int, 6, 1, 12, 1, 0.5");
    press("Enter");
    expect(onDone).not.toHaveBeenCalled();
    press("Enter", { ctrlKey: true });
    expect(onDone).toHaveBeenCalledWith([
      futility,
      { name: "Depth", kind: "int", start: 6, min: 1, max: 12, c_end: 1, r_end: 0.5 },
    ]);
  });

  it("finishes on leaving the field, leaving the setting as it was if nothing was typed", () => {
    const untouched = vi.fn();
    edit(untouched, { parameters: [futility] });
    act(() => field()?.focus());
    act(() => field()?.blur());
    expect(untouched).toHaveBeenCalledWith(undefined);

    // A fresh edit, as after the line closed.
    render({ row: row("parameters") });
    const typed = vi.fn();
    edit(typed);
    act(() => field()?.focus());
    type("Futility, float, 50, 0, 100, 2, 0.25");
    act(() => field()?.blur());
    expect(typed).toHaveBeenCalledWith([futility]);
  });

  it("leaves the setting as it was on Escape", () => {
    const onDone = vi.fn();
    edit(onDone);
    type("Futility, float, 50, 0, 100, 2, 0.25");
    press("Escape");
    expect(onDone).toHaveBeenCalledWith(undefined);
  });

  it("stays open on a line it can't read, saying which", () => {
    const onDone = vi.fn();
    edit(onDone);
    type("Futility, float, 50, 0, 100, 2");
    press("Enter", { ctrlKey: true });
    expect(onDone).not.toHaveBeenCalled();
    expect(container.querySelector('[role="alert"]')?.textContent).toBe(
      "Line 1: give name, int or float, start, min, max, c_end and r_end.",
    );
    expect(field()).not.toBeNull();
  });
});

describe("extra UCI options", () => {
  it("edits one complete field, can override to blank, and resets separately", () => {
    const onDone = vi.fn();
    const onReset = vi.fn();
    const renderOptions = (editing: boolean, options: string) =>
      render({
        row: row("dev.options"),
        editing,
        overrides: { "dev.options": options },
        onDone,
        onReset,
      });
    const type = (text: string) =>
      act(() => {
        const input = container.querySelector("input");
        if (!input) throw new Error("no options field");
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(
          input,
          text,
        );
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
      });
    renderOptions(true, "ABC=1 XYZ=2 QWE=3");
    expect(container.querySelectorAll("input")).toHaveLength(1);
    type("XYZ=5");
    expect(onDone).toHaveBeenLastCalledWith("XYZ=5");
    renderOptions(false, "XYZ=5");
    renderOptions(true, "XYZ=5");
    type("");
    expect(onDone).toHaveBeenLastCalledWith("");
    renderOptions(false, "");
    expect(container.textContent).toContain("None");
    expect(tag()?.textContent).toBe("Override");
    act(() => button("Reset Dev extra UCI options")?.click());
    expect(onReset).toHaveBeenCalledOnce();
  });
});

describe("adjudication editors", () => {
  const setInput = (label: string, value: string) => {
    const input = container.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`);
    if (!input) throw new Error(`no input ${label}`);
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  };

  it("edits resign adjudication in place, supports two-sided and explicit off", () => {
    const onDone = vi.fn();
    render({ row: row("resign"), editing: true, onDone });
    act(() => {
      setInput("Resign move count", "3");
      setInput("Resign score", "600");
      container.querySelector<HTMLInputElement>('input[aria-label="Resign two-sided"]')?.click();
    });
    act(() => {
      const apply = [...container.querySelectorAll("button")].find(
        (b) => b.textContent === "Apply",
      );
      apply?.click();
    });
    expect(onDone).toHaveBeenLastCalledWith({ move_count: 3, score: 600, two_sided: true });

    act(() => {
      const off = [...container.querySelectorAll("button")].find((b) => b.textContent === "Off");
      off?.click();
    });
    expect(onDone).toHaveBeenLastCalledWith(null);
  });

  it("edits draw adjudication in place and supports explicit off", () => {
    const onDone = vi.fn();
    render({ row: row("draw"), editing: true, onDone });
    act(() => {
      setInput("Draw starting move number", "34");
      setInput("Draw move count", "8");
      setInput("Draw score", "20");
    });
    act(() => {
      const apply = [...container.querySelectorAll("button")].find(
        (b) => b.textContent === "Apply",
      );
      apply?.click();
    });
    expect(onDone).toHaveBeenLastCalledWith({ move_number: 34, move_count: 8, score: 20 });

    act(() => {
      const off = [...container.querySelectorAll("button")].find((b) => b.textContent === "Off");
      off?.click();
    });
    expect(onDone).toHaveBeenLastCalledWith(null);
  });
});
