import { getRouteApi } from "@tanstack/react-router";
import { type ReactNode, useState } from "react";
import { useLiveTest } from "@/api/events";
import { type Test, useGetTest, useGetTestHistory } from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { copyText } from "@/lib/clipboard";
import { cn } from "@/lib/utils";
import { shortSha } from "./Field";
import { EloChart, PENTANOMIAL_LABELS, PentanomialChart } from "./TestCharts";
import { copySummary, statsLines } from "./testSummary";

const route = getRouteApi("/_app/tests/$testId");

export function stateLabel(state: Test["state"]): string {
  return { pending: "Pending", running: "Running", finished: "Finished" }[state];
}

const TYPE_LABELS: Record<Test["type"], string> = { fixed_games: "Fixed games" };

const STATE_STYLES: Record<Test["state"], string> = {
  pending: "bg-muted text-muted-foreground",
  running: "bg-sky-500/15 text-sky-600",
  finished: "bg-violet-500/15 text-violet-500",
};

/** One test's report. It follows the test's event stream, so it updates in place. */
export function TestReport() {
  const { testId } = route.useParams();
  useLiveTest(testId);
  const test = useGetTest(testId).data;
  const history = useGetTestHistory(testId).data;
  if (!test) return null;

  return (
    <div className="max-w-5xl space-y-5">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-muted-foreground w-full text-sm">
          {test.engine} · #{test.id} · {TYPE_LABELS[test.type]}
        </span>
        <h1 className="text-xl font-semibold">
          {test.dev.ref} <span className="text-muted-foreground">vs</span> {test.base.ref}
        </h1>
        <StateBadge state={test.state} />
      </header>

      <div className="grid gap-4 md:grid-cols-[1fr_300px]">
        <div className="relative min-w-0">
          <CopyButton test={test} />
          <pre
            className="bg-muted h-full rounded-lg border p-4 pr-20 font-mono text-sm leading-6 break-words whitespace-pre-wrap tabular-nums"
            data-testid="test-stats"
          >
            {statsLines(test).join("\n")}
          </pre>
        </div>
        <Panel title="Pentanomial" note={`Pairs by Dev's points: ${PENTANOMIAL_LABELS.join(", ")}`}>
          <PentanomialChart pentanomial={test.results.pentanomial} />
        </Panel>
      </div>

      <Panel title="Elo" note="With its 95% interval, by pairs played">
        <EloChart points={history?.points ?? []} />
      </Panel>

      <Panel title="Configuration">
        <Configuration test={test} />
      </Panel>
    </div>
  );
}

function StateBadge({ state }: { state: Test["state"] }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs font-medium",
        STATE_STYLES[state],
      )}
      data-testid="test-state"
    >
      {state === "running" && <span className="size-1.5 animate-pulse rounded-full bg-sky-500" />}
      {stateLabel(state)}
    </span>
  );
}

function Panel({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="min-w-0 rounded-lg border">
      <div className="flex flex-wrap items-baseline gap-x-2 border-b px-3 py-2">
        <h2 className="text-sm font-medium">{title}</h2>
        {note && <span className="text-muted-foreground text-xs">{note}</span>}
      </div>
      <div className="p-3">{children}</div>
    </section>
  );
}

function dateTime(iso: string): string {
  return new Date(iso).toLocaleString();
}

function Configuration({ test }: { test: Test }) {
  const rows: [string, ReactNode, string?][] = [
    ["Engine", test.engine],
    ["Dev", `${test.dev.ref} (${shortSha(test.dev.sha)})`, "dev-revision"],
    ["Base", `${test.base.ref} (${shortSha(test.base.sha)})`, "base-revision"],
    ["Time control", test.tc],
    ["Games", test.games.toLocaleString()],
    ["Author", test.author],
    ["Created", dateTime(test.created_at)],
    ["Finished", test.finished_at ? dateTime(test.finished_at) : "–"],
  ];
  return (
    <dl className="grid gap-x-6 text-sm sm:grid-cols-2">
      {rows.map(([term, value, testId]) => (
        <div key={term} className="flex gap-3 border-b py-1.5 last:border-b-0">
          <dt className="text-muted-foreground w-28 shrink-0">{term}</dt>
          <dd className="truncate font-mono" data-testid={testId}>
            {value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

const COPY_FEEDBACK_MS = 2000;
const COPY_LABELS = { idle: "Copy", copied: "Copied", failed: "Copy failed" };

/** Puts the Fishtest-style plain-text summary on the clipboard. */
function CopyButton({ test }: { test: Test }) {
  const [status, setStatus] = useState<keyof typeof COPY_LABELS>("idle");
  const copy = async () => {
    const url = new URL(`/tests/${test.id}`, window.location.origin).href;
    setStatus((await copyText(copySummary(test, url))) ? "copied" : "failed");
    window.setTimeout(() => setStatus("idle"), COPY_FEEDBACK_MS);
  };
  return (
    <Button variant="outline" size="sm" className="absolute top-2 right-2" onClick={copy}>
      {COPY_LABELS[status]}
    </Button>
  );
}
