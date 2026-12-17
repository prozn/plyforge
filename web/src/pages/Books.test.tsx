// @vitest-environment happy-dom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Book, User } from "@/api/generated/model";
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

function book(name: string, overrides: Partial<Book> = {}): Book {
  return {
    sha256: name.toLowerCase().padEnd(64, "0").slice(0, 64),
    state: "live",
    name,
    variant: "standard",
    format: "epd",
    positions: 3,
    size: 193,
    plies: null,
    filename: `${name}.epd`,
    added_by: "bea",
    added_at: "2026-01-01T12:00:00Z",
    deleted_by: null,
    deleted_at: null,
    in_use_by: [],
    defaults: [],
    ...overrides,
  };
}

const IN_USE = { in_use_by: [{ id: 4, title: "Wider aspiration", state: "running" as const }] };

interface Sent {
  method: string;
  path: string;
  params: URLSearchParams;
  body: unknown;
}

/**
 * The instance as the page sees it: `me` signed in, `listed` in the Books list, and
 * `current` what reading one Book afresh returns, by hash. Returns what the page sent.
 */
function serve(me: User, listed: Book[], current: Record<string, Book> = {}): Sent[] {
  const sent: Sent[] = [];
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input), "http://plyforge.test");
    const method = init?.method ?? "GET";
    sent.push({ method, path: url.pathname, params: url.searchParams, body: init?.body });
    if (url.pathname === "/api/v1/me") return Response.json(me);
    if (url.pathname === "/api/v1/books" && method === "GET") {
      return Response.json({ items: listed, total: listed.length, limit: 50, offset: 0 });
    }
    if (url.pathname === "/api/v1/books" && method === "POST") {
      return Response.json(book(url.searchParams.get("name") ?? ""), { status: 201 });
    }
    const sha = url.pathname.replace("/api/v1/books/", "");
    const found = current[sha] ?? listed.find((b) => b.sha256 === sha);
    if (found === undefined)
      return Response.json({ title: "Not Found", status: 404 }, { status: 404 });
    if (method === "DELETE") return Response.json({ ...found, state: "deleted" });
    return Response.json(found);
  });
  vi.stubGlobal("fetch", fetchMock);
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
  window.history.pushState({}, "", "/settings/books");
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

const rowOf = (name: string) =>
  [...container.querySelectorAll("tr")].find((row) => row.textContent?.includes(name));
const deleteIn = (name: string) =>
  [...(rowOf(name)?.querySelectorAll("button") ?? [])].find((b) => b.textContent === "Delete");

const buttonNamed = (name: string) =>
  [...container.querySelectorAll("button")].find((b) => b.textContent === name);

async function click(element: HTMLElement | undefined) {
  expect(element).toBeDefined();
  await act(async () => element?.click());
  await settle();
}

describe("the Books page", () => {
  it("offers Delete to the member who added a Book, and not to other members", async () => {
    serve({ username: "cy", role: "member", status: "active" }, [
      book("Theirs", { added_by: "bea" }),
      book("Mine", { added_by: "cy" }),
    ]);

    await openPage();

    expect(rowOf("Theirs")).toBeDefined();
    expect(deleteIn("Theirs")).toBeUndefined();
    expect(deleteIn("Mine")).toBeDefined();
  });

  it("offers approvers Delete on anyone's Book", async () => {
    serve({ username: "dee", role: "approver", status: "active" }, [book("Theirs")]);

    await openPage();

    expect(deleteIn("Theirs")).toBeDefined();
  });

  it("deletes a Book once nothing uses it, though the list still showed it in use", async () => {
    const listed = book("Openings", IN_USE);
    const sent = serve({ username: "bea", role: "member", status: "active" }, [listed], {
      [listed.sha256]: { ...listed, in_use_by: [] },
    });
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    await openPage();

    await click(deleteIn("Openings"));

    expect(confirm).toHaveBeenCalledOnce();
    expect(sent.some((r) => r.method === "DELETE" && r.path.endsWith(listed.sha256))).toBe(true);
  });

  it("shows what still uses a Book, and deletes nothing", async () => {
    const listed = book("Openings");
    const sent = serve({ username: "bea", role: "member", status: "active" }, [listed], {
      [listed.sha256]: {
        ...listed,
        ...IN_USE,
        defaults: [{ kind: "preset", type: null, engine: "stub", preset: "Fast" }],
      },
    });
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    await openPage();

    await click(deleteIn("Openings"));

    const status = container.querySelector('[role="status"]')?.textContent ?? "";
    expect(status).toContain(
      "Stop the test that uses it and choose another Book in the defaults that name it",
    );
    expect(status).toContain("#4 Wider aspiration");
    expect(status).toContain("stub, Preset Fast");
    expect(confirm).not.toHaveBeenCalled();
    expect(sent.some((r) => r.method === "DELETE")).toBe(false);
  });

  it("keeps Add Book closed until asked, so the table has the page's width", async () => {
    serve({ username: "bea", role: "member", status: "active" }, [book("Openings")]);

    await openPage();

    expect(container.querySelector('input[name="file"]')).toBeNull();
    await click(buttonNamed("Add Book"));
    expect(container.querySelector('input[name="file"]')).not.toBeNull();
  });

  it("uploads the chosen file as the body, with its name and variant, then closes", async () => {
    const sent = serve({ username: "bea", role: "member", status: "active" }, []);
    await openPage();
    await click(buttonNamed("Add Book"));
    const file = new File(["rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -\n"], "b.epd");
    const fileInput = container.querySelector<HTMLInputElement>('input[name="file"]');
    const nameInput = container.querySelector<HTMLInputElement>('input[name="name"]');
    const form = fileInput?.closest("form");
    expect(fileInput && nameInput && form).toBeTruthy();
    if (!fileInput || !nameInput || !form) return;
    const chosen = new DataTransfer();
    chosen.items.add(file);
    fileInput.files = chosen.files;
    nameInput.value = "Openings";

    await act(async () => form.requestSubmit());
    await settle();

    const posted = sent.find((r) => r.method === "POST");
    expect(posted?.body).toBe(file);
    expect(Object.fromEntries(posted?.params ?? [])).toEqual({
      name: "Openings",
      variant: "standard",
      filename: "b.epd",
    });
    expect(container.querySelector('[role="status"]')?.textContent).toBe("Added Openings.");
    expect(container.querySelector('input[name="file"]')).toBeNull();
  });
});
