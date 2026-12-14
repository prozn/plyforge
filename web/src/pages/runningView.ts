import { useState } from "react";

/** How the dashboard shows running tests: a live panel each, or table rows. */
export type RunningView = "panels" | "table";

// One key for everyone on this browser, so the choice holds in the Public view too.
const KEY = "plyforge.dashboard.running";

function read(): RunningView {
  try {
    return localStorage.getItem(KEY) === "table" ? "table" : "panels";
  } catch {
    return "panels";
  }
}

/** The Running section's view, kept per browser; panels until the viewer picks rows. */
export function useRunningView(): [RunningView, (view: RunningView) => void] {
  const [view, setState] = useState(read);
  function setView(next: RunningView) {
    setState(next);
    try {
      localStorage.setItem(KEY, next);
    } catch {
      // Storage may be blocked; the choice then lasts until the page is left.
    }
  }
  return [view, setView];
}
