// @vitest-environment happy-dom
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@/testing/dom";
import { type ChartColours, eloColours, pentanomialFills, useChartColours } from "./chartColours";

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
});

afterEach(() => {
  document.documentElement.removeAttribute("style");
});

describe("useChartColours", () => {
  it("reads the chart's colours from the theme's tokens", () => {
    setToken("--foreground", "#16181c");
    setToken("--positive", "#13804f");
    setToken("--negative", "#c53a3a");

    mount(<Probe />);

    expect(last()).toMatchObject({
      line: "#16181c",
      pass: "#13804f",
      fail: "#c53a3a",
    });
  });

  it("draws the Elo band as a faint wash of the line's colour", () => {
    setToken("--foreground", "#C2562A");

    mount(<Probe />);

    expect(last().band).toBe("rgba(194, 86, 42, 0.08)");
  });

  it("reads them again when the system colour scheme changes", () => {
    setToken("--foreground", "#16181c");
    mount(<Probe />);

    setToken("--foreground", "#e8eaed");
    act(() => scheme.switch(true));

    expect(last().line).toBe("#e8eaed");
  });

  it("falls back to mid-tones when a token is unset", () => {
    setToken("--foreground", "not a colour");

    mount(<Probe />);

    expect(last()).toMatchObject({ line: "#8a9099", pass: "#36b981", fail: "#e06464" });
  });
});

const THEMED: ChartColours = {
  axis: "#8a9099",
  grid: "#e1e3e7",
  line: "#16181c",
  lineSoft: "rgba(92, 98, 108, 0.8)",
  band: "rgba(22, 24, 28, 0.08)",
  bar: "#6b717b",
  pass: "#13804f",
  fail: "#c53a3a",
};

describe("eloColours", () => {
  it("draws Dev ahead in the pass colour and behind in the fail colour", () => {
    expect(eloColours(THEMED, "positive")).toEqual({
      line: "#13804f",
      lineSoft: "rgba(19, 128, 79, 0.7)",
      band: "rgba(19, 128, 79, 0.14)",
    });
    expect(eloColours(THEMED, "negative").line).toBe("#c53a3a");
  });

  it("keeps the neutral line while the interval straddles 0", () => {
    expect(eloColours(THEMED, "neutral")).toMatchObject({
      line: THEMED.line,
      lineSoft: THEMED.lineSoft,
      band: THEMED.band,
    });
  });
});

describe("pentanomialFills", () => {
  it("runs from strong red for LL through neutral to strong green for WW", () => {
    expect(pentanomialFills(THEMED)).toEqual([
      "rgba(197, 58, 58, 0.85)",
      "rgba(197, 58, 58, 0.5)",
      "rgba(107, 113, 123, 0.5)",
      "rgba(19, 128, 79, 0.5)",
      "rgba(19, 128, 79, 0.85)",
    ]);
  });
});
