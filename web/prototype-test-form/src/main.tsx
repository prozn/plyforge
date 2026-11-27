// PROTOTYPE, throwaway. Three variants of the test-creation form with stacked defaults, for wayfinder ticket
// "The test-creation form with per-engine defaults". Switch with ?variant=A|B|C or the floating bar / ←→ keys.
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { initialState } from "./model";
import { makeApi } from "./api";
import { SnapshotPanel, Switcher, getParams } from "./shared";
import { VariantA } from "./VariantA";
import { VariantB } from "./VariantB";
import { VariantC } from "./VariantC";

const NAMES = { A: "Inline form", B: "Summary + overrides", C: "Layer table" };

function App() {
  const [s, set] = useState(initialState);
  const [, force] = useState(0);
  useEffect(() => { const f = () => force((x) => x + 1); addEventListener("popstate", f); return () => removeEventListener("popstate", f); }, []);
  const variant = getParams().get("variant") ?? "A";
  const a = makeApi(s, set);
  return <div className="min-h-screen pb-24">
    <header className="border-b border-zinc-800 px-4 py-2 flex items-center gap-4 text-sm">
      <span className="font-semibold">plyforge</span>
      <span className="text-zinc-500">Tests</span><span className="text-zinc-500">Engines</span><span className="text-zinc-500">Workers</span>
      <span className="ml-auto text-zinc-600 text-xs">state is shared across variants · try a Kestrel Base, the SMP preset, SPSA</span>
    </header>
    {variant === "B" ? <VariantB a={a} /> : variant === "C" ? <VariantC a={a} /> : <VariantA a={a} />}
    <div className="max-w-6xl mx-auto px-4"><SnapshotPanel s={s} /></div>
    <Switcher variants={["A", "B", "C"]} names={NAMES} current={variant} />
  </div>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
