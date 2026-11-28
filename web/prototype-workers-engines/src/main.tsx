// PROTOTYPE, throwaway. Workers and Engines pages for wayfinder ticket "The Workers and Engines pages".
// One page, three variants per area: ?view=workers|engines&id=<worker id | engine name>&variant=A|B|C
// Variant B adds a top-level "Files" page (?view=files); variant C puts Books under Settings (?view=settings).
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { Shell, Switcher, getParams } from "./shared";
import { WorkersView, WORKER_NAMES } from "./Workers";
import { EnginesView, ENGINE_NAMES } from "./Engines";

function App() {
  const [, force] = useState(0);
  useEffect(() => { const f = () => force((x) => x + 1); addEventListener("popstate", f); return () => removeEventListener("popstate", f); }, []);
  const p = getParams();
  let view = p.get("view") ?? "workers";
  const variant = p.get("variant") ?? "A";
  if (view === "files" && variant !== "B") view = "engines";
  const area = view === "workers" ? "workers" : "engines";
  const names = area === "workers" ? WORKER_NAMES : ENGINE_NAMES;
  const extraNav = variant === "B" ? [{ key: "files", label: "Files" }] : undefined;
  const placeholder = (view === "tests" || (view === "settings" && variant !== "C"));
  return <Shell section={view} extraNav={extraNav}>
    {placeholder ? <p className="text-zinc-500">Not part of this prototype. Use the Engines and Workers tabs.</p>
      : area === "workers" ? <WorkersView key={variant} variant={variant} id={p.get("id")} />
      : <EnginesView key={variant} variant={variant} id={p.get("id")} sub={p.get("sub")} />}
    <Switcher variants={["A", "B", "C"]} names={names} current={variant} />
  </Shell>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
