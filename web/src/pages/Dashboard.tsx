import { Link } from "@tanstack/react-router";
import { useLiveTests } from "@/api/events";
import { useListTests } from "@/api/generated/plyforge";
import { buttonVariants } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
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
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Test</TableHead>
            <TableHead>State</TableHead>
            <TableHead className="hidden sm:table-cell">Engine</TableHead>
            <TableHead>Dev vs Base</TableHead>
            <TableHead className="hidden sm:table-cell">TC</TableHead>
            <TableHead className="text-right">Games</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {tests.data.items.map((test) => (
            <TableRow key={test.id}>
              <TableCell>
                <Link
                  to="/tests/$testId"
                  params={{ testId: test.id }}
                  className="font-medium underline-offset-4 hover:underline"
                >
                  #{test.id}
                </Link>
              </TableCell>
              <TableCell>{stateLabel(test)}</TableCell>
              <TableCell className="hidden sm:table-cell">{test.engine}</TableCell>
              <TableCell className="font-mono text-xs">
                {test.dev.ref} ({shortSha(test.dev.sha)}) vs {test.base.ref}
              </TableCell>
              <TableCell className="hidden font-mono text-xs sm:table-cell">{test.tc}</TableCell>
              <TableCell className="text-right whitespace-nowrap tabular-nums">
                {test.results.games}
                {test.games !== null && ` / ${test.games}`}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </>
  );
}
