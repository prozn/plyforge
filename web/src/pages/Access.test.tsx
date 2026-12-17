// @vitest-environment happy-dom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { InstanceSettings, User } from "@/api/generated/model";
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

const ADMIN: User = { username: "ada", role: "admin", status: "active" };

const SETTINGS: InstanceSettings = {
  open_registration: false,
  public_view: false,
  allow_search_engines: false,
  github_sign_in: false,
  github_client_id: null,
  github_client_secret_set: false,
  github_callback_url: "http://plyforge.test/auth/github/callback",
  max_book_mb: 512,
  max_network_mb: 512,
  pgn_retention_days: null,
  pgn_max_mb: null,
};

/** The instance as the Access page sees it. Returns the settings changes the page sent. */
function serve(initial: InstanceSettings = SETTINGS): unknown[] {
  const patches: unknown[] = [];
  let settings = initial;
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const url = new URL(String(input), "http://plyforge.test");
      if (url.pathname === "/api/v1/me") return Response.json(ADMIN);
      if (url.pathname === "/api/v1/instance/settings") {
        if (init?.method === "PATCH") {
          const body = JSON.parse(String(init.body));
          patches.push(body);
          const { github_client_secret: secret, ...rest } = body;
          settings = { ...settings, ...rest, github_client_secret_set: secret !== undefined };
        }
        return Response.json(settings);
      }
      return Response.json({ title: "Not Found", status: 404 }, { status: 404 });
    }),
  );
  return patches;
}

async function settle() {
  for (let round = 0; round < 10; round += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

async function openPage() {
  window.history.pushState({}, "", "/settings/access");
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

/** The switch named by the row title `title`. */
function switchFor(title: string): HTMLButtonElement {
  const heading = [...container.querySelectorAll("h2")].find((h) => h.textContent === title);
  const found = container.querySelector<HTMLButtonElement>(
    `[role='switch'][aria-labelledby='${heading?.id}']`,
  );
  if (!heading || !found) throw new Error(`no switch for ${title}`);
  return found;
}

const button = (name: string) =>
  [...container.querySelectorAll("button")].find((b) => b.textContent === name);

describe("Access", () => {
  it("saves each switch as it is flipped", async () => {
    const patches = serve();
    await openPage();

    await act(async () => switchFor("Public view").click());
    await settle();
    await act(async () => switchFor("Open registration").click());
    await settle();

    expect(patches).toEqual([{ public_view: true }, { open_registration: true }]);
    expect(switchFor("Public view").getAttribute("aria-checked")).toBe("true");
    expect(switchFor("Search engines").getAttribute("aria-checked")).toBe("false");
  });

  it("lets GitHub sign-in be switched on only once its OAuth app is saved", async () => {
    const patches = serve();
    await openPage();
    expect(switchFor("GitHub sign-in").disabled).toBe(true);

    await act(async () => button("Set up OAuth app")?.click());
    const form = container.querySelector("input[name='github_client_id']")?.closest("form");
    const field = (name: string) =>
      container.querySelector<HTMLInputElement>(`input[name='${name}']`);
    const clientId = field("github_client_id");
    const secret = field("github_client_secret");
    if (!form || !clientId || !secret) throw new Error("no OAuth app form");
    clientId.value = "Ov23li";
    secret.value = "shh";
    await act(async () => form.requestSubmit());
    await settle();

    expect(patches).toEqual([{ github_client_id: "Ov23li", github_client_secret: "shh" }]);
    expect(container.querySelector("input[name='github_client_secret']")).toBeNull();
    expect(button("Edit OAuth app")).toBeDefined();
    expect(switchFor("GitHub sign-in").disabled).toBe(false);
  });

  it("lets GitHub sign-in be switched off even without an OAuth app", async () => {
    const patches = serve({ ...SETTINGS, github_sign_in: true });
    await openPage();

    await act(async () => switchFor("GitHub sign-in").click());
    await settle();

    expect(patches).toEqual([{ github_sign_in: false }]);
    expect(switchFor("GitHub sign-in").disabled).toBe(true);
  });
});
