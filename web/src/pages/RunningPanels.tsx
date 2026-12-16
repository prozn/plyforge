import type { Test } from "@/api/generated/model";
import { count } from "@/lib/format";
import {
  ComparisonCell,
  EloCell,
  EloChart,
  LlrChart,
  ProgressCell,
  sprtBounds,
  TestId,
} from "./dashboardCells";
import { progress } from "./dashboardLabels";
import { formatDuration, TEST_TYPE_LABELS } from "./testLabels";

const CHART_WIDTH = 200;
const CHART_HEIGHT = 44;
// On phones the chart moves under the text and takes its width.
const PHONE_WIDE = "max-sm:w-full";

/** A live panel for each running test: what it is, a chart of how it's going, its Elo. */
export function RunningPanels({ tests }: { tests: Test[] }) {
  return (
    <div className="grid gap-2" data-testid="running-panels">
      {tests.map((test) => (
        <RunningPanel key={test.id} test={test} />
      ))}
    </div>
  );
}

function RunningPanel({ test }: { test: Test }) {
  return (
    <article
      className="bg-card hover:border-border-strong group grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-3 rounded-lg border px-4 py-3 sm:grid-cols-[minmax(0,1fr)_200px_7.5rem]"
      aria-label={`Test #${test.id}`}
      data-testid="running-panel"
    >
      <div className="min-w-0">
        <div className="flex min-w-0 items-center gap-2">
          <TestId test={test} />
          <ComparisonCell test={test} inline />
        </div>
        <Meta test={test} />
      </div>
      <div className="col-span-full row-start-2 min-w-0 sm:col-span-1 sm:row-start-auto">
        <Chart test={test} />
      </div>
      <div className="col-start-2 row-start-1 text-right sm:col-start-auto sm:row-start-auto">
        <EloCell test={test} large />
      </div>
    </article>
  );
}

/** Type and bounds · TC, how far it has come, ETA, workers, and engine · author. */
function Meta({ test }: { test: Test }) {
  const shown = progress(test);
  const strong = "text-foreground font-medium tabular-nums";
  return (
    <div className="text-muted-foreground mt-1.5 flex flex-wrap gap-x-3.5 gap-y-1 text-xs">
      <span>
        {TEST_TYPE_LABELS[test.type]}
        {test.sprt && ` ${sprtBounds(test.sprt)}`} · <span className="font-mono">{test.tc}</span>
      </span>
      {shown.kind === "llr" ? (
        <>
          <span>
            LLR <span className={strong}>{shown.text}</span> / {shown.bounds}
          </span>
          <span>
            <span className={strong}>{count(test.results.games)}</span> games
          </span>
        </>
      ) : (
        <span>
          <span className={strong}>{shown.done}</span> / {shown.total} {shown.unit}
        </span>
      )}
      <span>
        ETA <span className={strong}>{formatDuration(test.eta_seconds)}</span>
      </span>
      <span>
        <span className={strong}>{test.workers}</span> {test.workers === 1 ? "worker" : "workers"}
      </span>
      <span>
        {test.engine} · {test.author}
      </span>
    </div>
  );
}

/**
 * Always visible: an SPRT's LLR between its bounds, a Fixed-games test's Elo with its
 * band, or an SPSA test's progress (its convergence chart is on the test page).
 */
function Chart({ test }: { test: Test }) {
  const empty = (
    <div className="text-muted-foreground flex h-11 items-center text-xs">No games yet</div>
  );
  if (test.type === "spsa") {
    return (
      <div className="pt-3">
        <ProgressCell test={test} />
      </div>
    );
  }
  if (test.sprt) {
    const trend = test.llr_trend;
    if (!trend || trend.length < 2) return empty;
    return (
      <LlrChart
        trend={trend}
        lower={test.sprt.lower}
        upper={test.sprt.upper}
        width={CHART_WIDTH}
        height={CHART_HEIGHT}
        className={PHONE_WIDE}
      />
    );
  }
  const trend = test.elo_trend;
  if (!trend || trend.length < 2) return empty;
  return (
    <EloChart trend={trend} width={CHART_WIDTH} height={CHART_HEIGHT} className={PHONE_WIDE} />
  );
}
