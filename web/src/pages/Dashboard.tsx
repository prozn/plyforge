import { Link } from "@tanstack/react-router";
import { useLiveTests } from "@/api/events";
import { useListTests } from "@/api/generated/plyforge";
import { buttonVariants } from "@/components/ui/button";
import { PageHeader, shortSha } from "./Field";
import { stateLabel } from "./TestReport";

export function Dashboard() {
  useLiveTests();
  const tests = useListTests();
  if (!tests.data) return null;

  if (tests.data.items.length === 0) {
    return (
      <section className="rounded-xl border border-dashed px-6 py-16 text-center">
        <h1 className="text-lg font-semibold">No tests yet</h1>
        <p className="text-muted-foreground mt-1 text-sm">
          Register an Engine, then create a test and start a worker to play it.
        </p>
        <Link to="/tests/new" className={buttonVariants({ className: "mt-4" })}>
          New test
        </Link>
      </section>
    );
  }

  return (
    <>
      <PageHeader title="Tests">
        <Link to="/tests/new" className={buttonVariants({ size: "sm" })}>
          New test
        </Link>
      </PageHeader>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-muted-foreground text-left">
            <tr className="border-b">
              <th className="py-2 pr-4 last:pr-0 font-medium">Test</th>
              <th className="py-2 pr-4 last:pr-0 font-medium">State</th>
              <th className="hidden py-2 pr-4 font-medium sm:table-cell">Engine</th>
              <th className="py-2 pr-4 last:pr-0 font-medium">Dev vs Base</th>
              <th className="hidden py-2 pr-4 font-medium sm:table-cell">TC</th>
              <th className="py-2 pr-4 last:pr-0 text-right font-medium">Games</th>
            </tr>
          </thead>
          <tbody>
            {tests.data.items.map((test) => (
              <tr key={test.id} className="border-b">
                <td className="py-2 pr-4 last:pr-0">
                  <Link
                    to="/tests/$testId"
                    params={{ testId: test.id }}
                    className="font-medium underline-offset-4 hover:underline"
                  >
                    #{test.id}
                  </Link>
                </td>
                <td className="py-2 pr-4 last:pr-0">{stateLabel(test.state)}</td>
                <td className="hidden py-2 pr-4 sm:table-cell">{test.engine}</td>
                <td className="py-2 pr-4 last:pr-0 font-mono text-xs">
                  {test.dev.ref} ({shortSha(test.dev.sha)}) vs {test.base.ref}
                </td>
                <td className="hidden py-2 pr-4 font-mono text-xs sm:table-cell">{test.tc}</td>
                <td className="py-2 pr-4 text-right whitespace-nowrap tabular-nums last:pr-0">
                  {test.results.games} / {test.games}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
