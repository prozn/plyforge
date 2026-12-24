// The dashboard's cells, shared by its tables and the Running section's live panels.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { Ban, CircleCheck, CircleX, Ellipsis, Flag, TriangleAlert } from "lucide-react";
import { type ReactNode, useCallback, useMemo, useRef, useState } from "react";
import { getListTestsQueryKey } from "@/api/generated";
import type { EloTrendPoint, SprtSettings, Test } from "@/api/generated/model";
import { Floating } from "@/components/ui/floating";
import { itemLink } from "@/components/ui/link";
import { problemMessages } from "@/lib/problems";
import { type Significance, significance } from "@/lib/significance";
import { useDismiss } from "@/lib/useDismiss";
import { cn } from "@/lib/utils";
import { WORK_ACTION_LABELS } from "./ActionBar";
import {
  type Comparison,
  comparison,
  comparisonText,
  type EndedKind,
  eloSummary,
  endedKind,
  planned,
  progress,
  relativeTime,
} from "./dashboardLabels";
import { CALLS, CONFIRMATIONS, type StateAction } from "./TestActions";
import { controlActions, showsProgress, TEST_TYPE_LABELS } from "./testLabels";

const route = getRouteApi("/_app");

const SIGNIFICANCE_TEXT: Record<Significance, string> = {
  positive: "text-positive",
  negative: "text-negative",
  neutral: "",
};

/** `#id` and the test's problem and priority badges, on one line. */
export function TestId({ test }: { test: Test }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <Link
        to="/tests/$testId"
        params={{ testId: test.id }}
        className={cn(itemLink, "font-semibold")}
      >
        #{test.id}
      </Link>
      {test.build_failing && (
        <span
          className="bg-negative-soft text-negative inline-flex h-5 items-center rounded px-1"
          role="img"
          aria-label="Build failing"
          title="Build failing: a worker failed to build this test's engines, and none has built them"
          data-testid="build-failing"
        >
          <TriangleAlert className="size-3.5" strokeWidth={1.75} aria-hidden="true" />
        </span>
      )}
      {test.priority !== 0 && (
        <span
          className="bg-muted text-muted-foreground inline-flex h-5 items-center rounded border px-1.5 text-[11px] font-semibold"
          title={`Priority ${test.priority} · Throughput ${test.throughput}`}
        >
          P{test.priority}
        </span>
      )}
    </span>
  );
}

/** The Test cell: `#id` and badges over `engine · author`. */
export function TestCell({ test }: { test: Test }) {
  return (
    <>
      <div>
        <TestId test={test} />
      </div>
      <div className="text-muted-foreground truncate text-xs max-sm:hidden">
        {test.engine} · {test.author}
      </div>
    </>
  );
}

const devTint = "text-brand-tint font-mono";

/**
 * What a test compares, as a primary and a secondary part. `inline` puts both on one
 * line, as a live panel's heading does.
 */
export function ComparisonCell({ test, inline }: { test: Test; inline?: boolean }) {
  return <ComparisonText shown={comparison(test)} inline={inline} />;
}

/** `ComparisonCell` for a comparison already worked out, as a page without whole tests
 * has. */
export function ComparisonText({ shown, inline }: { shown: Comparison; inline?: boolean }) {
  let primary: ReactNode;
  let secondary: ReactNode;
  if (shown.kind === "spsa") {
    primary = <span className={cn(devTint, "text-[13px] font-medium")}>{shown.revision}</span>;
    secondary = <span className="text-muted-foreground text-xs">{shown.tuning}</span>;
  } else if (shown.kind === "titled") {
    primary = <span className="text-sm font-medium">{shown.title}</span>;
    secondary = (
      <span className="text-muted-foreground font-mono text-xs">
        <span className="text-brand-tint font-medium">{shown.dev}</span> vs {shown.base}
      </span>
    );
  } else {
    primary = <span className={cn(devTint, "text-[13px] font-medium")}>{shown.dev}</span>;
    secondary = <span className="text-muted-foreground font-mono text-xs">vs {shown.base}</span>;
  }
  const full = comparisonText(shown);
  if (inline) {
    return (
      <span className="flex min-w-0 items-baseline gap-2" title={full}>
        <span className="truncate">{primary}</span>
        <span className="truncate">{secondary}</span>
      </span>
    );
  }
  return (
    <div className="min-w-0" title={full} data-testid="comparison">
      <div className="truncate">{primary}</div>
      <div className="truncate">{secondary}</div>
    </div>
  );
}

/** A small bordered tag naming the test's type. */
export function TypeTag({ test }: { test: Test }) {
  return (
    <span className="border-border-strong inline-flex h-5 items-center rounded border px-1.5 text-[11px] font-semibold tracking-wide">
      {TEST_TYPE_LABELS[test.type]}
    </span>
  );
}

/** An SPRT's Elo bounds, such as `[0, 5]`. */
export function sprtBounds(sprt: Pick<SprtSettings, "elo0" | "elo1">): string {
  return `[${sprt.elo0}, ${sprt.elo1}]`;
}

/** The type tag and an SPRT's bounds, over the time control; one line on phones. */
export function TypeCell({ test }: { test: Test }) {
  return (
    <div className="max-sm:flex max-sm:items-center max-sm:gap-2">
      <div className="flex items-center gap-1.5 whitespace-nowrap">
        <TypeTag test={test} />
        {test.sprt && (
          <span className="text-muted-foreground text-xs tabular-nums">
            {sprtBounds(test.sprt)}
          </span>
        )}
      </div>
      <div className="text-muted-foreground truncate font-mono text-xs sm:mt-0.5">{test.tc}</div>
    </div>
  );
}

/** The Elo and its 95% interval, coloured only when significant; a dash for SPSA. */
export function EloCell({ test, large }: { test: Test; large?: boolean }) {
  const elo = eloSummary(test);
  if (!elo) return <span className="text-muted-foreground text-xs">—</span>;
  return (
    <div data-testid="elo" data-significance={elo.significance}>
      <div
        className={cn(
          "font-semibold tabular-nums",
          large ? "text-xl leading-tight" : "text-sm",
          SIGNIFICANCE_TEXT[elo.significance],
        )}
      >
        {elo.value}
      </div>
      <div className="text-muted-foreground text-xs whitespace-nowrap tabular-nums">
        {elo.interval}
      </div>
    </div>
  );
}

/**
 * A 6px bar with a line of text under it: an SPRT's LLR between its bounds, or the
 * share of games or iterations played. A paused test's bar takes the warning colour.
 */
export function ProgressCell({ test }: { test: Test }) {
  const shown = progress(test);
  const paused = test.state === "paused";
  const [hovered, setHovered] = useState(false);
  const bar = useRef<HTMLDivElement>(null);
  const tip = useRef<HTMLDivElement>(null);
  if (shown.kind === "count") {
    return (
      <div data-testid="progress">
        <div className="bg-progress-track h-1.5 overflow-hidden rounded-full">
          <div
            className={cn("h-full rounded-full", paused ? "bg-warning" : "bg-progress")}
            style={{ width: `${shown.fraction * 100}%` }}
          />
        </div>
        <div className="text-muted-foreground mt-1 flex justify-between gap-2 text-xs whitespace-nowrap tabular-nums">
          <span>
            <span className="text-foreground font-medium">{shown.done}</span> / {shown.total}{" "}
            {shown.unit}
          </span>
          <span>{shown.percent}</span>
        </div>
      </div>
    );
  }
  const { llr, lower, upper } = shown;
  const at = (value: number) => (Math.min(upper, Math.max(lower, value)) - lower) / (upper - lower);
  const zero = at(0);
  const end = at(llr);
  return (
    <div
      ref={bar}
      data-testid="progress"
      onPointerEnter={() => setHovered(true)}
      onPointerLeave={() => setHovered(false)}
    >
      <div className="bg-progress-track relative h-1.5 rounded-full">
        <div className="bg-subtle absolute -inset-y-0.5 w-px" style={{ left: `${zero * 100}%` }} />
        <div
          className={cn(
            "absolute inset-y-0",
            llr >= 0 ? "bg-positive" : "bg-negative",
            paused && "opacity-55",
          )}
          style={{ left: `${Math.min(zero, end) * 100}%`, width: `${Math.abs(end - zero) * 100}%` }}
        />
      </div>
      <div className="text-muted-foreground mt-1 flex justify-between gap-2 text-xs whitespace-nowrap tabular-nums">
        <span>
          LLR <span className="text-foreground font-medium">{shown.text}</span> / {shown.bounds}
        </span>
        <span>{shown.games}</span>
      </div>
      {hovered && test.llr_trend && test.llr_trend.length >= 2 && (
        <Floating
          anchor={bar}
          ref={tip}
          side="above"
          align="start"
          className="bg-card border-border-strong pointer-events-none rounded-md border px-2.5 py-2 shadow-lg"
        >
          <LlrChart trend={test.llr_trend} lower={lower} upper={upper} width={160} height={36} />
          <div className="text-muted-foreground mt-1 text-xs whitespace-nowrap tabular-nums">
            LLR {llr.toFixed(2)} ({lower.toFixed(2)}, {upper.toFixed(2)}) · {shown.games}
          </div>
        </Floating>
      )}
    </div>
  );
}

/**
 * What a queued test will play, or its progress so far if it was resumed after a pause.
 */
export function PlannedCell({ test }: { test: Test }) {
  if (showsProgress(test)) return <ProgressCell test={test} />;
  const label = planned(test);
  const [amount, unit] = label.startsWith("until") ? [null, label] : label.split(" ");
  return (
    <span className="text-sm whitespace-nowrap" data-testid="planned">
      {amount && <span className="font-medium tabular-nums">{amount} </span>}
      <span className="text-muted-foreground text-xs">{unit}</span>
    </span>
  );
}

const ENDED: Record<EndedKind, [string, typeof Flag, string]> = {
  passed: ["Passed", CircleCheck, "text-positive bg-positive-soft"],
  failed: ["Failed", CircleX, "text-negative bg-negative-soft"],
  finished: ["Finished", Flag, "text-muted-foreground"],
  cancelled: ["Cancelled", Ban, "text-muted-foreground"],
};

/** How the test ended. Only this badge ever says that a test passed. */
export function EndedCell({ test }: { test: Test }) {
  const kind = endedKind(test);
  const [label, Icon, style] = ENDED[kind];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded py-0.5 text-[13px] font-medium",
        (kind === "passed" || kind === "failed") && "pr-2 pl-1.5",
        style,
      )}
      data-testid="ended"
    >
      <Icon className="size-3.5" strokeWidth={1.75} aria-hidden="true" />
      {label}
    </span>
  );
}

/** When the test ended, relative to now, with the exact time on hover. */
export function EndedAtCell({ test }: { test: Test }) {
  if (!test.finished_at) return null;
  return (
    <time
      dateTime={test.finished_at}
      title={new Date(test.finished_at).toLocaleString()}
      className="text-muted-foreground text-xs whitespace-nowrap"
    >
      {relativeTime(test.finished_at, new Date())}
    </time>
  );
}

/**
 * An SPRT's LLR over its history between its bounds: the bounds faint at the top and
 * bottom, and zero dashed.
 */
export function LlrChart({
  trend,
  lower,
  upper,
  width,
  height,
  className,
}: {
  trend: number[];
  lower: number;
  upper: number;
  width: number;
  height: number;
  className?: string;
}) {
  // Clamped to the bounds, so an ended SPRT's last LLR stays inside the chart.
  const y = (llr: number) =>
    height - ((Math.min(upper, Math.max(lower, llr)) - lower) / (upper - lower)) * height;
  const points = trend
    .map((llr, i) => `${((i / (trend.length - 1)) * width).toFixed(1)},${y(llr).toFixed(1)}`)
    .join(" ");
  const last = trend.at(-1) ?? 0;
  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      className={cn("block max-w-full", last >= 0 ? "text-positive" : "text-negative", className)}
      role="img"
      aria-label="LLR trend"
    >
      <line x1={0} x2={width} y1={0.5} y2={0.5} className="stroke-positive" strokeOpacity={0.35} />
      <line
        x1={0}
        x2={width}
        y1={height - 0.5}
        y2={height - 0.5}
        className="stroke-negative"
        strokeOpacity={0.35}
      />
      <line
        x1={0}
        x2={width}
        y1={y(0)}
        y2={y(0)}
        className="stroke-border-strong"
        strokeDasharray="2 3"
      />
      <polyline
        points={points}
        fill="none"
        stroke="currentColor"
        strokeWidth={1.5}
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

/** Elo over games with its 95% band, and zero dashed. */
export function EloChart({
  trend,
  width,
  height,
  className,
}: {
  trend: EloTrendPoint[];
  width: number;
  height: number;
  className?: string;
}) {
  const first = trend[0]?.games ?? 0;
  const span = (trend.at(-1)?.games ?? 0) - first || 1;
  const top = Math.max(0, ...trend.map((p) => p.high));
  const bottom = Math.min(0, ...trend.map((p) => p.low));
  const range = top - bottom || 1;
  const x = (games: number) => (((games - first) / span) * width).toFixed(1);
  const y = (elo: number) => (height - ((elo - bottom) / range) * height).toFixed(1);
  const line = trend.map((p) => `${x(p.games)},${y(p.elo)}`).join(" ");
  const band = [
    ...trend.map((p) => `${x(p.games)},${y(p.high)}`),
    ...trend.toReversed().map((p) => `${x(p.games)},${y(p.low)}`),
  ].join(" ");
  const latest = trend.at(-1);
  const colour = { positive: "text-positive", negative: "text-negative", neutral: "text-progress" }[
    significance(latest)
  ];
  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      className={cn("block max-w-full", colour, className)}
      role="img"
      aria-label="Elo trend"
    >
      <polygon points={band} fill="currentColor" fillOpacity={0.15} />
      <line
        x1={0}
        x2={width}
        y1={y(0)}
        y2={y(0)}
        className="stroke-border-strong"
        strokeDasharray="2 3"
      />
      <polyline
        points={line}
        fill="none"
        stroke="currentColor"
        strokeWidth={1.5}
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

/**
 * A `⋯` button, shown on hover, opening what the viewer may do with the test: open it,
 * clone it, and the state changes its header offers. Editing and deleting stay on the
 * test page.
 */
export function RowActions({ test }: { test: Test }) {
  const { me } = route.useRouteContext();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const inside = useMemo(() => [trigger, menu], []);
  useDismiss(open, close, inside);
  const change = useMutation({
    mutationFn: (action: StateAction) => CALLS[action](test.id),
    onSuccess: async () => {
      close();
      // The event stream patches the lists too; this covers a missed event.
      await queryClient.invalidateQueries({ queryKey: getListTestsQueryKey() });
    },
  });
  const actions = me
    ? controlActions(test, me).filter(
        (action): action is StateAction => action !== "edit" && action !== "delete",
      )
    : [];
  const item =
    "hover:bg-muted rounded-sm px-3 py-1.5 text-left text-sm disabled:opacity-50 whitespace-nowrap";
  const menuId = `test-${test.id}-actions`;
  return (
    <div className="flex justify-end">
      <button
        ref={trigger}
        type="button"
        className={cn(
          "text-subtle hover:bg-border hover:text-foreground rounded p-1 transition-opacity",
          "focus-visible:opacity-100 group-hover:opacity-100",
          open ? "opacity-100" : "opacity-0",
        )}
        aria-label={`Actions for test #${test.id}`}
        aria-expanded={open}
        aria-controls={menuId}
        onClick={() => setOpen(!open)}
      >
        <Ellipsis className="size-4" strokeWidth={1.75} aria-hidden="true" />
      </button>
      {open && (
        <Floating
          anchor={trigger}
          ref={menu}
          id={menuId}
          side="below"
          align="end"
          className="bg-card grid min-w-36 rounded-md border p-1 shadow-lg"
        >
          <Link to="/tests/$testId" params={{ testId: test.id }} className={item}>
            Open
          </Link>
          {me && Object.keys(test.sources).length > 0 && (
            <Link to="/tests/new" search={{ clone: test.id }} className={item}>
              Clone
            </Link>
          )}
          {actions.map((action) => (
            <button
              key={action}
              type="button"
              className={item}
              disabled={change.isPending}
              onClick={() => {
                const question = CONFIRMATIONS[action];
                if (question && !window.confirm(question)) return;
                change.mutate(action);
              }}
            >
              {WORK_ACTION_LABELS[action]}
            </button>
          ))}
          {change.error && (
            <p className="text-negative max-w-56 px-3 py-1.5 text-xs" role="alert">
              {problemMessages(change.error).join(" ")}
            </p>
          )}
        </Floating>
      )}
    </div>
  );
}
