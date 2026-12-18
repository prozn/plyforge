// @vitest-environment happy-dom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BuildLog, User } from "@/api/generated/model";
import { copyText } from "@/lib/clipboard";
import { makeRouter } from "@/router";

vi.mock("@/lib/clipboard", () => ({ copyText: vi.fn(async () => true) }));

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  localStorage.clear();
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
  vi.mocked(copyText).mockClear();
});

const ME: User = { username: "bea", role: "member", status: "active" };

const BUILD_LOG: BuildLog = {
  worker: "box-1",
  side: "base",
  error: "make -j exited with 2",
  log: "cc -O3 -c search.c\nsearch.c:12: error: expected ';'\n",
  since: "2026-12-18T12:00:00Z",
};

/** The instance as the build log page sees it, with `buildLog` the worker's. */
function serve(buildLog: BuildLog = BUILD_LOG) {
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input) => {
      const url = new URL(String(input), "http://plyforge.test");
      if (url.pathname === "/api/v1/me") return Response.json(ME);
      if (url.pathname === "/api/v1/tests/7/workers/w1/build-log") return Response.json(buildLog);
      return Response.json({ title: "Not Found", status: 404 }, { status: 404 });
    }),
  );
}

async function settle() {
  for (let round = 0; round < 10; round += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

async function openPage() {
  window.history.pushState({}, "", "/tests/7/workers/w1/build-log");
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = makeRouter(queryClient);
  await act(async () =>
    root.render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    ),
  );
  await settle();
}

const button = (label: string) =>
  [...container.querySelectorAll("button")].find((b) => b.textContent === label);
const log = () => container.querySelector('[data-testid="build-log"]');

describe("the build log page", () => {
  it("copies the log as it is, without a header", async () => {
    serve();
    await openPage();

    await act(async () => button("Copy")?.click());

    expect(copyText).toHaveBeenCalledWith(BUILD_LOG.log);
    expect(button("Copied")).toBeDefined();
  });

  it("wraps lines when asked, and remembers it for the next build log", async () => {
    serve();
    await openPage();
    expect(log()?.classList).not.toContain("whitespace-pre-wrap");

    await act(async () => button("Wrap lines")?.click());

    expect(button("Wrap lines")?.getAttribute("aria-pressed")).toBe("true");
    expect(log()?.classList).toContain("whitespace-pre-wrap");

    act(() => root.unmount());
    root = createRoot(container);
    await openPage();

    expect(button("Wrap lines")?.getAttribute("aria-pressed")).toBe("true");
  });

  it("offers no controls when the build printed nothing", async () => {
    serve({ ...BUILD_LOG, log: "" });
    await openPage();

    expect(log()?.textContent).toBe("The build printed nothing.");
    expect(container.querySelectorAll("section button")).toHaveLength(0);
  });
});
