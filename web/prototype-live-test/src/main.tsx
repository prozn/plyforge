// PROTOTYPE, throwaway. Live test page + tests dashboard variants for wayfinder ticket "The live test page".
// Two surfaces, each with three variants, on one page: ?view=dashboard|test&test=<id>&variant=A|B|C
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { useInstance } from "./sim";
import { Shell, getParams, go } from "./shared";
import { Dashboard } from "./Dashboard";
import { TestPage } from "./TestPage";

function App() {
  const tests = useInstance();
  const [, force] = useState(0);
  useEffect(() => { const f = () => force((x) => x + 1); addEventListener("popstate", f); return () => removeEventListener("popstate", f); }, []);
  const p = getParams();
  const view = p.get("view") ?? "dashboard";
  const variant = p.get("variant") ?? "A";
  const t = tests.find((x) => String(x.id) === p.get("test")) ?? tests[0];
  const samples = [[412, "SPRT, problems"], [413, "SPRT, failing"], [410, "SPSA"], [411, "Fixed-games"], [401, "SPRT, finished"]] as const;
  return <Shell crumbs={view === "test" && <span className="flex gap-2 items-center">
    <span className="text-zinc-600">sample:</span>
    {samples.map(([id, l]) => <button key={id} onClick={() => go({ test: String(id) })} className={`rounded px-1.5 py-0.5 text-xs ${t.id === id ? "bg-zinc-700 text-white" : "hover:text-white"}`}>{l}</button>)}
  </span>}>
    {view === "test" ? <TestPage t={t} variant={variant} /> : <Dashboard tests={tests} variant={variant} />}
  </Shell>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
