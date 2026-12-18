import { getRouteApi, Link } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { useGetBuildLog } from "@/api/generated";
import type { BuildLog as BuildLogData } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { itemLink } from "@/components/ui/link";
import { Panel } from "@/components/ui/panel";
import { copyText } from "@/lib/clipboard";
import { useStoredToggle } from "@/lib/useStoredChoice";
import { cn } from "@/lib/utils";

const route = getRouteApi("/_app/tests/$testId/workers/$workerId/build-log");

const SIDES = { dev: "Dev", base: "Base" };

// The pressed look of an outline toggle, as the Dashboard's filters use.
const PRESSED = "border-brand bg-brand-soft text-brand-tint hover:bg-brand-soft";

/** Why a worker failed to build one side of a test, with the end of its build output. */
export function BuildLog() {
  const { testId, workerId } = route.useParams();
  const query = useGetBuildLog(testId, workerId);
  const buildLog = query.data;
  return (
    <div className="space-y-4">
      <Link
        to="/tests/$testId"
        params={{ testId }}
        className="text-muted-foreground hover:text-foreground text-sm"
      >
        ← Test #{testId}
      </Link>
      <h1 className="text-2xl font-semibold tracking-tight">Build log</h1>
      {query.isError && (
        <p role="alert" className="text-destructive text-sm">
          No build log: the worker isn't Blocked from this test by a failed build.
        </p>
      )}
      {buildLog && (
        <>
          <div className="space-y-1">
            <p className="text-muted-foreground text-sm">
              <Link
                to="/workers/$workerId"
                params={{ workerId }}
                className={cn(itemLink, "text-foreground font-medium")}
              >
                {buildLog.worker}
              </Link>
              {" · "}
              {SIDES[buildLog.side]} · {new Date(buildLog.since).toLocaleString()}
            </p>
            <p className="text-destructive text-sm font-medium">{buildLog.error}</p>
          </div>
          <Output log={buildLog.log} />
        </>
      )}
    </div>
  );
}

/** The build's output, opened at its end, where the error usually is. */
function Output({ log }: { log: BuildLogData["log"] }) {
  const pre = useRef<HTMLPreElement>(null);
  const [wrap, setWrap] = useStoredToggle("plyforge.buildLog.wrap");
  const [copied, setCopied] = useState<boolean | null>(null);

  const toEnd = () => scrollToEnd(pre.current);
  // The panel mounts once the log has loaded, so this opens it at the end.
  useEffect(() => scrollToEnd(pre.current), []);

  const controls = log && (
    <div className="flex items-center gap-2">
      <Button
        variant="outline"
        size="sm"
        aria-pressed={wrap}
        className={cn(wrap && PRESSED)}
        onClick={() => setWrap(!wrap)}
      >
        Wrap lines
      </Button>
      {/* A phone scrolls the log by touch, and the three buttons don't fit its width. */}
      <Button variant="outline" size="sm" className="hidden sm:inline-flex" onClick={toEnd}>
        Jump to end
      </Button>
      <Button variant="outline" size="sm" onClick={async () => setCopied(await copyText(log))}>
        {copied === null ? "Copy" : copied ? "Copied" : "Copy failed"}
      </Button>
    </div>
  );

  return (
    <Panel title="Output" hint="The last 64 KB of the build's output" action={controls} flush>
      <pre
        ref={pre}
        className={cn(
          "max-h-[70vh] overflow-auto p-3 font-mono text-xs leading-5",
          wrap ? "whitespace-pre-wrap wrap-anywhere" : "whitespace-pre",
        )}
        data-testid="build-log"
      >
        {log || "The build printed nothing."}
      </pre>
    </Panel>
  );
}

function scrollToEnd(element: HTMLElement | null) {
  element?.scrollTo({ top: element.scrollHeight });
}
