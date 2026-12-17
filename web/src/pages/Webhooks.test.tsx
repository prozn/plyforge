// @vitest-environment happy-dom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { NewWebhook, User } from "@/api/generated/model";
import { pagedResponse } from "@/api/pagedResponse";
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

const CREATED: NewWebhook = {
  id: 7,
  name: "Team chat",
  url: "https://hooks.example/abc",
  format: "json",
  enabled: true,
  auto_disabled_at: null,
  created_at: "2026-12-17T10:00:00Z",
  engines: [],
  event_types: [],
  test_types: [],
  secret: "whsec_once",
};

/**
 * The instance as the Webhooks page sees it: the first create is refused as a duplicate
 * name and the next succeeds. Returns how many creates the page sent.
 */
function serve(): { creates: number } {
  const sent = { creates: 0 };
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const url = new URL(String(input), "http://plyforge.test");
      if (url.pathname === "/api/v1/me") return Response.json(ADMIN);
      if (url.pathname === "/api/v1/webhooks" && init?.method === "POST") {
        sent.creates += 1;
        if (sent.creates === 1) {
          return Response.json(
            { title: "Conflict", status: 409, detail: "A webhook is already called Team chat." },
            { status: 409, headers: { "Content-Type": "application/problem+json" } },
          );
        }
        return Response.json(CREATED, { status: 201 });
      }
      if (url.pathname === "/api/v1/webhooks") return pagedResponse(url, []);
      if (url.pathname === "/api/v1/engines") return pagedResponse(url, []);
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

async function openPage() {
  window.history.pushState({}, "", "/settings/webhooks");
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

const button = (name: string) =>
  [...container.querySelectorAll("button")].find((b) => b.textContent === name);

/** The input the label `text` names, or null. */
function inputLabelled(text: string): HTMLInputElement | null {
  const label = [...container.querySelectorAll("label")].find((l) => l.textContent === text);
  const input = label && document.getElementById(label.htmlFor);
  return input instanceof HTMLInputElement ? input : null;
}

/** Types into a controlled input, as React hears it. */
async function type(label: string, value: string) {
  const input = inputLabelled(label);
  if (!input) throw new Error(`no ${label} input`);
  const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  await act(async () => {
    setValue?.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function submit() {
  const form = inputLabelled("Name")?.closest("form");
  await act(async () => form?.requestSubmit());
  await settle();
}

describe("creating a webhook", () => {
  it("keeps the form and what was typed on an error, then closes it and shows the secret", async () => {
    const sent = serve();
    await openPage();
    expect(inputLabelled("Name")).toBeNull();

    await act(async () => button("New webhook")?.click());
    await type("Name", "Team chat");
    await type("URL", "https://hooks.example/abc");
    await submit();

    expect(sent.creates).toBe(1);
    expect(inputLabelled("Name")?.value).toBe("Team chat");
    expect(container.textContent).toContain("A webhook is already called Team chat.");

    await submit();

    expect(sent.creates).toBe(2);
    expect(inputLabelled("Name")).toBeNull();
    expect(container.textContent).toContain("Created Team chat.");
    expect(container.querySelector("[role='status'] pre")?.textContent).toBe("whsec_once");
  });
});
