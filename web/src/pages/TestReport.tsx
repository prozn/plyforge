import { getRouteApi } from "@tanstack/react-router";
import { useState } from "react";
import { type Test, TestState, useGetTest } from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { copyText } from "@/lib/clipboard";
import { PageHeader, shortSha } from "./Field";
import { copySummary, statsLines } from "./testSummary";

const route = getRouteApi("/_app/tests/$testId");
// Until live updates arrive over SSE, a test that isn't finished is polled.
const POLL_MS = 5000;

const PENTANOMIAL_LABELS = ["LL", "LD", "WL+DD", "WD", "WW"];

export function stateLabel(state: Test["state"]): string {
  return { pending: "Pending", running: "Running", finished: "Finished" }[state];
}

/** One test's report: what it plays and its results so far. */
export function TestReport() {
  const { testId } = route.useParams();
  const query = useGetTest(testId, {
    query: {
      refetchInterval: (q) => (q.state.data?.state === TestState.finished ? false : POLL_MS),
    },
  });
  const test = query.data;
  if (!test) return null;

  return (
    <>
      <PageHeader title={`Test ${test.id}`}>
        <span className="rounded-md border px-2 py-0.5 text-sm" data-testid="test-state">
          {stateLabel(test.state)}
        </span>
      </PageHeader>
      <dl className="mb-6 grid grid-cols-[8rem_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Engine</dt>
        <dd>{test.engine}</dd>
        <dt className="text-muted-foreground">Dev</dt>
        <dd className="font-mono" data-testid="dev-revision">
          {test.dev.ref} ({shortSha(test.dev.sha)})
        </dd>
        <dt className="text-muted-foreground">Base</dt>
        <dd className="font-mono" data-testid="base-revision">
          {test.base.ref} ({shortSha(test.base.sha)})
        </dd>
        <dt className="text-muted-foreground">Time control</dt>
        <dd className="font-mono">{test.tc}</dd>
        <dt className="text-muted-foreground">Author</dt>
        <dd>{test.author}</dd>
      </dl>
      <div className="mb-2 flex items-center">
        <h2 className="text-sm font-medium">Results</h2>
        <CopyButton test={test} />
      </div>
      <pre
        className="bg-muted overflow-x-auto rounded-md p-4 font-mono text-sm"
        data-testid="test-stats"
      >
        {statsLines(test).join("\n")}
      </pre>
      <p className="text-muted-foreground mt-2 text-xs">
        Pentanomial buckets, by Dev's points per pair: {PENTANOMIAL_LABELS.join(", ")}.
      </p>
    </>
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
    <Button variant="outline" size="sm" className="ml-auto" onClick={copy}>
      {COPY_LABELS[status]}
    </Button>
  );
}
