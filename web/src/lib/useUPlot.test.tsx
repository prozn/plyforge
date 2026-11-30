// @vitest-environment happy-dom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import type uPlot from "uplot";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type ChartOptions, type PlotLike, useUPlot } from "./useUPlot";

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

/** Records what the hook asks of uPlot, in place of drawing on a canvas. */
class FakePlot implements PlotLike {
  data: uPlot.AlignedData;
  sizes: { width: number; height: number }[] = [];
  destroyed = false;

  constructor(
    readonly options: uPlot.Options,
    data: uPlot.AlignedData,
    readonly target: HTMLElement,
  ) {
    this.data = data;
  }

  setData(data: uPlot.AlignedData) {
    this.data = data;
  }

  setSize(size: { width: number; height: number }) {
    this.sizes.push(size);
  }

  destroy() {
    this.destroyed = true;
  }
}

/** Lets a test resize the chart's container. */
class FakeResizeObserver {
  static observers: FakeResizeObserver[] = [];
  constructor(readonly callback: () => void) {
    FakeResizeObserver.observers.push(this);
  }
  observe() {}
  disconnect() {
    FakeResizeObserver.observers = FakeResizeObserver.observers.filter((o) => o !== this);
  }
}

let plots: FakePlot[];
const create = (options: uPlot.Options, data: uPlot.AlignedData, target: HTMLElement) => {
  const plot = new FakePlot(options, data, target);
  plots.push(plot);
  return plot;
};

let width = 640;
let container: HTMLDivElement;
let root: Root;

function Chart({ options, data }: { options: ChartOptions; data: uPlot.AlignedData }) {
  const ref = useUPlot(options, data, create);
  return <div ref={ref} data-testid="chart" />;
}

function render(options: ChartOptions, data: uPlot.AlignedData) {
  act(() => root.render(<Chart options={options} data={data} />));
}

function only(): FakePlot {
  expect(plots).toHaveLength(1);
  const [plot] = plots;
  if (!plot) throw new Error("no plot");
  return plot;
}

const options: ChartOptions = { height: 200, series: [{}, { label: "Elo" }] };

beforeEach(() => {
  plots = [];
  width = 640;
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(() => width);
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("useUPlot", () => {
  it("draws one chart in its element, as wide as the element", () => {
    render(options, [
      [1, 2],
      [3, 4],
    ]);

    const plot = only();
    expect(plot.target).toBe(container.querySelector("[data-testid=chart]"));
    expect(plot.options).toMatchObject({ width: 640, height: 200, series: options.series });
    expect(plot.data).toEqual([
      [1, 2],
      [3, 4],
    ]);
  });

  it("gives the same chart new data instead of drawing another", () => {
    render(options, [[1], [3]]);

    render(options, [
      [1, 2],
      [3, 5],
    ]);

    expect(only().data).toEqual([
      [1, 2],
      [3, 5],
    ]);
  });

  it("draws a new chart when the options change", () => {
    render(options, [[1], [3]]);
    const first = only();

    render({ ...options, height: 300 }, [[1], [3]]);

    expect(first.destroyed).toBe(true);
    expect(plots.at(-1)?.options).toMatchObject({ height: 300 });
    expect(plots.at(-1)?.data).toEqual([[1], [3]]);
  });

  it("follows its element's width", () => {
    render(options, [[1], [3]]);

    width = 320;
    for (const observer of FakeResizeObserver.observers) observer.callback();

    expect(only().sizes).toEqual([{ width: 320, height: 200 }]);
  });

  it("removes the chart when the component goes", () => {
    render(options, [[1], [3]]);
    const plot = only();

    act(() => root.render(null));

    expect(plot.destroyed).toBe(true);
    expect(FakeResizeObserver.observers).toEqual([]);
  });
});
