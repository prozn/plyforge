import { getRouteApi, Link } from "@tanstack/react-router";
import { useGetBuildLog } from "@/api/generated";
import { inlineLink } from "@/components/ui/link";
import { cn } from "@/lib/utils";
import { PageHeader } from "./Field";

const route = getRouteApi("/_app/tests/$testId/workers/$workerId/build-log");

const SIDES = { dev: "Dev", base: "Base" };

/** Why a worker failed to build one side of a test, with the end of its build output. */
export function BuildLog() {
  const { testId, workerId } = route.useParams();
  const query = useGetBuildLog(testId, workerId);
  const buildLog = query.data;
  return (
    <div className="max-w-5xl space-y-4">
      <PageHeader title="Build log">
        <Link to="/tests/$testId" params={{ testId }} className={cn(inlineLink, "text-sm")}>
          Back to test #{testId}
        </Link>
      </PageHeader>
      {query.isError && (
        <p role="alert" className="text-destructive text-sm">
          No build log: the worker isn't Blocked from this test by a failed build.
        </p>
      )}
      {buildLog && (
        <>
          <p className="text-sm">
            {buildLog.worker} failed to build {SIDES[buildLog.side]}: {buildLog.error}
            <span className="text-muted-foreground">
              {" "}
              · {new Date(buildLog.since).toLocaleString()}
            </span>
          </p>
          <pre
            className="bg-muted max-h-[70vh] overflow-auto rounded-lg border p-4 font-mono text-xs leading-5 whitespace-pre"
            data-testid="build-log"
          >
            {buildLog.log || "The build printed nothing."}
          </pre>
        </>
      )}
    </div>
  );
}
