// @vitest-environment happy-dom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type ChartColours, useChartColours, withAlpha } from "./chartColours";

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

describe("withAlpha", () => {
  it("turns a hex colour into rgba with the given alpha", () => {
    expect(withAlpha("#C2562A", 0.1)).toBe("rgba(194, 86, 42, 0.1)");
    expect(withAlpha("#0c0d0f", 0.5)).toBe("rgba(12, 13, 15, 0.5)");
  });
});

/** A system colour scheme a test can switch, as `matchMedia` reports it. */
class FakeScheme {
  dark = false;
  listeners = new Set<() => void>();
  matchMedia = (query: string) => ({
    media: query,
    matches: this.dark,
    addEventListener: (_type: string, listener: () => void) => this.listeners.add(listener),
    removeEventListener: (_type: string, listener: () => void) => this.listeners.delete(listener),
  });
  switch(dark: boolean) {
    this.dark = dark;
    for (const listener of this.listeners) listener();
  }
}

let scheme: FakeScheme;
let seen: ChartColours[];
let container: HTMLDivElement;
let root: Root;

function Probe() {
  seen.push(useChartColours());
  return null;
}

function last(): ChartColours {
  const colours = seen.at(-1);
  if (!colours) throw new Error("never rendered");
  return colours;
}

function setToken(name: string, value: string) {
  document.documentElement.style.setProperty(name, value);
}

beforeEach(() => {
  scheme = new FakeScheme();
  vi.stubGlobal("matchMedia", scheme.matchMedia);
  seen = [];
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.documentElement.removeAttribute("style");
  vi.unstubAllGlobals();
});

describe("useChartColours", () => {
  it("reads the chart's colours from the theme's tokens", () => {
    setToken("--foreground", "#16181c");
    setToken("--positive", "#13804f");
    setToken("--negative", "#c53a3a");

    act(() => root.render(<Probe />));

    expect(last()).toMatchObject({
      line: "#16181c",
      pass: "#13804f",
      fail: "#c53a3a",
    });
  });

  it("reads them again when the system colour scheme changes", () => {
    setToken("--foreground", "#16181c");
    act(() => root.render(<Probe />));

    setToken("--foreground", "#e8eaed");
    act(() => scheme.switch(true));

    expect(last().line).toBe("#e8eaed");
  });

  it("falls back to mid-tones when a token is unset", () => {
    setToken("--foreground", "not a colour");

    act(() => root.render(<Probe />));

    expect(last()).toMatchObject({ line: "#8a9099", pass: "#36b981", fail: "#e06464" });
  });
});
