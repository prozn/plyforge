// @vitest-environment happy-dom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Engine, User } from "@/api/generated/model";
import { makeRouter } from "@/router";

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
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

const ENGINE: Engine = {
  slug: "stub",
  name: "Stub",
  repo_url: "https://example.test/stub.git",
  default_base_ref: "main",
  reference_nps: 1_000_000,
  build_profiles: [],
  presets: [],
  owners: ["bea"],
  forks: [],
  credential_set_at: null,
  archived_at: null,
  tests: { total: 0, queued: 0, running: 0, last_created_at: null },
};

const OWNER: User = { username: "bea", role: "member", status: "active" };

interface Sent {
  method: string;
  path: string;
  body: unknown;
}

/** The instance as the Engine page sees it, with `me` signed in and `engine` the Engine.
 * An edit saves as sent. Returns what the page sent. */
function serve(me: User, engine: Engine = ENGINE): Sent[] {
  const sent: Sent[] = [];
  let shown = engine;
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const url = new URL(String(input), "http://plyforge.test");
      const method = init?.method ?? "GET";
      const body = typeof init?.body === "string" ? JSON.parse(init.body) : init?.body;
      sent.push({ method, path: url.pathname, body });
      if (url.pathname === "/api/v1/me") return Response.json(me);
      if (url.pathname === "/api/v1/engines/stub" && method === "PATCH") {
        shown = { ...shown, ...body };
        return Response.json(shown);
      }
      if (url.pathname === "/api/v1/engines/stub") return Response.json(shown);
      if (url.pathname === "/api/v1/engines/stub/networks") {
        return Response.json({ items: [], total: 0, limit: 50, offset: 0 });
      }
      if (url.pathname === "/api/v1/tests") {
        return Response.json({ items: [], total: 0, limit: 10, offset: 0 });
      }
      return Response.json({ title: "Not Found", status: 404 }, { status: 404 });
    }),
  );
  return sent;
}

async function settle() {
  for (let round = 0; round < 10; round += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

async function openPage(path: string) {
  window.history.pushState({}, "", path);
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

const headings = () => [...container.querySelectorAll("h2")].map((h) => h.textContent);
const panel = (title: string) =>
  [...container.querySelectorAll("section")].find(
    (section) => section.querySelector("h2")?.textContent === title,
  );
const buttonIn = (element: Element | undefined, label: string) =>
  [...(element?.querySelectorAll("button") ?? [])].find((b) => b.textContent === label);
const tabLinks = () =>
  [...container.querySelectorAll('nav[aria-label="Stub sections"] a')].map((a) => ({
    href: a.getAttribute("href"),
    current: a.getAttribute("aria-current"),
  }));

describe("the Engine page's tabs", () => {
  it("opens on Overview, with a link to each tab", async () => {
    serve(OWNER);

    await openPage("/settings/engines/stub");

    // In reading order, as a phone stacks them.
    expect(headings()).toEqual(["Repository", "Recent tests", "Owners · 1"]);
    expect(tabLinks()).toEqual([
      { href: "/settings/engines/stub", current: "page" },
      { href: "/settings/engines/stub?tab=builds", current: null },
      { href: "/settings/engines/stub?tab=defaults", current: null },
    ]);
  });

  it.each([
    ["builds", ["Build profiles · 0", "Networks · 0"]],
    ["defaults", ["Test defaults", "Presets · 0"]],
  ])("opens the tab ?tab=%s names", async (tab, panels) => {
    serve(OWNER);

    await openPage(`/settings/engines/stub?tab=${tab}`);

    expect(headings()).toEqual(panels);
  });

  it("opens Overview for a ?tab= it doesn't know", async () => {
    serve(OWNER);

    await openPage("/settings/engines/stub?tab=nonsense");

    expect(headings()).toContain("Repository");
  });
});

describe("the Engine page", () => {
  it("edits the Engine in the Repository panel", async () => {
    const sent = serve(OWNER);
    await openPage("/settings/engines/stub");

    await act(async () => buttonIn(panel("Repository"), "Edit")?.click());
    const form = panel("Repository")?.querySelector<HTMLFormElement>("form");
    const nps = form?.querySelector<HTMLInputElement>('input[name="reference_nps"]');
    expect(nps).toBeTruthy();
    if (!form || !nps) return;
    nps.value = "2000000";
    await act(async () => form.requestSubmit());
    await settle();

    const patch = sent.find((r) => r.method === "PATCH");
    expect(patch?.body).toMatchObject({ reference_nps: 2_000_000 });
    expect(panel("Repository")?.querySelector("form")).toBeNull();
    expect(panel("Repository")?.textContent).toContain("2,000,000");
  });

  it("says an archived Engine is read-only, offering no Edit", async () => {
    serve(OWNER, { ...ENGINE, archived_at: "2026-03-01T12:00:00Z" });

    await openPage("/settings/engines/stub");

    const banner = container.querySelector('[data-testid="engine-archived-banner"]');
    expect(banner?.textContent).toContain("Archived on");
    expect(banner?.textContent).toContain("Read-only apart from Unarchive and deleting Networks");
    expect(buttonIn(panel("Repository"), "Edit")).toBeUndefined();
  });
});
