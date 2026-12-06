// @vitest-environment happy-dom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { InstanceSettings, InstanceStorage, User } from "@/api/generated/model";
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
  github_sign_in: false,
  github_client_id: null,
  github_client_secret_set: false,
  github_callback_url: "http://plyforge.test/auth/github/callback",
  max_book_mb: 512,
  max_network_mb: 512,
  pgn_retention_days: null,
  pgn_max_mb: null,
};

const NONE = { bytes: 0, orphaned_files: 0, orphaned_bytes: 0 };

interface Sent {
  method: string;
  path: string;
  body: unknown;
}

/**
 * The instance as the Settings page sees it: storage answers with each of `storages` in
 * turn, the last one from then on, or fails when there is none. Returns what the page sent.
 */
function serve(storages: InstanceStorage[]): Sent[] {
  const sent: Sent[] = [];
  let settings = SETTINGS;
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const url = new URL(String(input), "http://plyforge.test");
      const method = init?.method ?? "GET";
      const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
      sent.push({ method, path: url.pathname, body });
      if (url.pathname === "/api/v1/me") return Response.json(ADMIN);
      if (url.pathname === "/api/v1/instance/settings") {
        if (method === "PATCH") settings = { ...settings, ...body };
        return Response.json(settings);
      }
      if (url.pathname === "/api/v1/instance/storage") {
        const storage = storages.length > 1 ? storages.shift() : storages[0];
        if (storage) return Response.json(storage);
        return Response.json({ title: "Server error", status: 500 }, { status: 500 });
      }
      if (url.pathname.startsWith("/api/v1/instance/defaults/")) return Response.json({});
      if (url.pathname === "/api/v1/books") {
        return Response.json({ items: [], total: 0, limit: 200, offset: 0 });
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

async function openPage() {
  window.history.pushState({}, "", "/settings");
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

const section = (title: string) =>
  [...container.querySelectorAll("section")].find(
    (element) => element.querySelector("h2")?.textContent === title,
  );

function typeInto(name: string, value: string) {
  const input = container.querySelector<HTMLInputElement>(`input[name='${name}']`);
  if (!input) throw new Error(`no ${name} input`);
  input.value = value;
}

describe("Settings", () => {
  it("shows each kind's total and flags its orphaned files", async () => {
    serve([
      {
        books: { bytes: 1536, orphaned_files: 2, orphaned_bytes: 2048 },
        networks: { bytes: 3 * 1024 * 1024, orphaned_files: 0, orphaned_bytes: 0 },
        pgns: NONE,
      },
    ]);

    await openPage();

    const storage = section("Storage")?.textContent ?? "";
    expect(storage).toContain("Books");
    expect(storage).toContain("1.5 KB");
    expect(storage).toContain("2 orphaned files, 2 KB");
    expect(storage).toContain("3 MB");
    expect(storage).toContain("0 B");
    expect(storage.match(/orphaned files?, /g)).toHaveLength(1);
  });

  it("saves both size caps and shows the totals again, which saving may change", async () => {
    const before = { books: NONE, networks: NONE, pgns: { ...NONE, bytes: 2048 } };
    const after = { books: NONE, networks: NONE, pgns: NONE };
    const sent = serve([before, after]);
    await openPage();

    typeInto("max_book_mb", "100");
    typeInto("max_network_mb", "200");
    const form = section("Size caps")?.querySelector("form");
    await act(async () => form?.requestSubmit());
    await settle();

    const patches = sent.filter((request) => request.method === "PATCH");
    expect(patches.map((request) => request.body)).toEqual([
      { max_book_mb: 100, max_network_mb: 200 },
    ]);
    expect(section("Storage")?.textContent).not.toContain("2 KB");
  });

  it("keeps the size caps when the totals can't be read", async () => {
    serve([]);

    await openPage();

    expect(container.querySelector("input[name='max_book_mb']")).not.toBeNull();
    expect(container.querySelector("input[name='max_network_mb']")).not.toBeNull();
  });
});
