import { getRouteApi } from "@tanstack/react-router";
import { type Test, TestState, useGetTest } from "@/api/generated/plyforge";
import { PageHeader, shortSha } from "./Field";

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
  const { results } = test;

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
      <pre className="bg-muted rounded-md p-4 font-mono text-sm" data-testid="test-stats">
        {`Games: ${results.games} of ${test.games}  W: ${results.wins}  L: ${results.losses}  D: ${results.draws}\n`}
        {`Ptnml(0-2): [${results.pentanomial.join(", ")}]`}
      </pre>
      <p className="text-muted-foreground mt-2 text-xs">
        Pentanomial buckets, by Dev's points per pair: {PENTANOMIAL_LABELS.join(", ")}.
      </p>
    </>
  );
}
