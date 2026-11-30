// The one place React meets uPlot: every chart draws through this hook.
import { useEffect, useRef } from "react";
import uPlot from "uplot";
import "uplot/dist/uPlot.min.css";

/** uPlot's options without the width, which follows the chart's element. */
export type ChartOptions = Omit<uPlot.Options, "width">;

/** The part of a uPlot chart the hook drives. */
export interface PlotLike {
  setData(data: uPlot.AlignedData): void;
  setSize(size: { width: number; height: number }): void;
  destroy(): void;
}

export type CreatePlot = (
  options: uPlot.Options,
  data: uPlot.AlignedData,
  target: HTMLElement,
) => PlotLike;

const createUPlot: CreatePlot = (options, data, target) => new uPlot(options, data, target);

/**
 * Draws a chart in the element the returned ref is attached to. New `data` goes to
 * the same chart, so it updates in place; new `options` draw a new chart, so keep
 * them stable with `useMemo`. The chart follows its element's width.
 */
export function useUPlot(
  options: ChartOptions,
  data: uPlot.AlignedData,
  create: CreatePlot = createUPlot,
) {
  const element = useRef<HTMLDivElement>(null);
  const plot = useRef<PlotLike | null>(null);
  // The chart is drawn with the latest data, read when the options change.
  const latest = useRef({ data, create });
  latest.current = { data, create };

  useEffect(() => {
    const target = element.current;
    if (!target) return;
    const chart = latest.current.create(
      { ...options, width: target.clientWidth },
      latest.current.data,
      target,
    );
    plot.current = chart;
    const resize = new ResizeObserver(() =>
      chart.setSize({ width: target.clientWidth, height: options.height }),
    );
    resize.observe(target);
    return () => {
      resize.disconnect();
      chart.destroy();
      plot.current = null;
    };
  }, [options]);

  useEffect(() => {
    plot.current?.setData(data);
  }, [data]);

  return element;
}
