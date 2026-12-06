// @vitest-environment happy-dom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Engine, Network, User } from "@/api/generated/model";
import { makeRouter } from "@/router";

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;
// The answers to uploads sent so far, which `answerUploads` gives.
let unanswered: (() => void)[] = [];
// The Engine the page shows: ENGINE unless a test archives it.
let shownEngine: Engine;

beforeEach(() => {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  unanswered = [];
  shownEngine = ENGINE;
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

function network(name: string, overrides: Partial<Network> = {}): Network {
  return {
    sha256: name.toLowerCase().padEnd(64, "0").slice(0, 64),
    state: "live",
    name,
    is_default: false,
    size: 1536,
    filename: `${name}.nnue`,
    added_by: "bea",
    added_at: "2026-01-01T12:00:00Z",
    deleted_by: null,
    deleted_at: null,
    in_use_by: [],
    presets: [],
    ...overrides,
  };
}

interface Sent {
  method: string;
  path: string;
  params: URLSearchParams;
  body: unknown;
}

/** How the instance answers an upload: its status and body. */
interface Answer {
  status: number;
  body: unknown;
}

/**
 * The instance as the Engine page sees it: `me` signed in and `listed` the Engine's
 * Networks, deleted ones too. Uploads, sent with XMLHttpRequest for their progress, get
 * `answer`. A change of default gets `refusal` if given, and a deletion `deletion`, or the
 * Network as deleted. A Network read on its own is as `fresh` has it, else as listed.
 * Returns what the page sent.
 */
function serve(
  me: User,
  listed: Network[],
  answer?: (params: URLSearchParams) => Answer,
  refusal?: Answer,
  deletion?: Answer,
  fresh: Network[] = listed,
): Sent[] {
  const sent: Sent[] = [];
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input), "http://plyforge.test");
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : init?.body;
    sent.push({ method, path: url.pathname, params: url.searchParams, body });
    if (url.pathname === "/api/v1/me") return Response.json(me);
    if (url.pathname === "/api/v1/engines/stub") return Response.json(shownEngine);
    if (url.pathname === "/api/v1/engines/stub/networks") {
      const deleted = url.searchParams.get("deleted");
      const items = listed.filter(
        (n) => deleted === null || (n.state === "deleted") === (deleted === "true"),
      );
      return Response.json({ items, total: items.length, limit: 50, offset: 0 });
    }
    const deleting = url.pathname.match(/^\/api\/v1\/engines\/stub\/networks\/(\w+)$/);
    if (deleting && method === "GET") {
      return Response.json(fresh.find((n) => n.sha256 === deleting[1]));
    }
    if (deleting && method === "DELETE") {
      if (deletion) return Response.json(deletion.body, { status: deletion.status });
      const gone = listed.find((n) => n.sha256 === deleting[1]);
      return Response.json({ ...gone, state: "deleted" });
    }
    if (url.pathname === "/api/v1/engines/stub/default-network") {
      if (refusal) return Response.json(refusal.body, { status: refusal.status });
      const chosen = listed.find((n) => n.sha256 === body?.sha256);
      return Response.json({ network: chosen ? { ...chosen, is_default: true } : null });
    }
    if (url.pathname === "/api/v1/tests") {
      return Response.json({ items: [], total: 0, limit: 8, offset: 0 });
    }
    return Response.json({ title: "Not Found", status: 404 }, { status: 404 });
  });
  vi.stubGlobal("fetch", fetchMock);

  class FakeXhr {
    status = 0;
    statusText = "";
    responseText = "";
    upload: { onprogress: ((event: ProgressEvent) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    private method = "";
    private url = "";

    open(method: string, url: string) {
      this.method = method;
      this.url = url;
    }

    setRequestHeader() {}

    send(body: unknown) {
      const url = new URL(this.url, "http://plyforge.test");
      sent.push({ method: this.method, path: url.pathname, params: url.searchParams, body });
      const size = body instanceof Blob ? body.size : 0;
      this.upload.onprogress?.(
        new ProgressEvent("progress", { lengthComputable: true, loaded: size / 2, total: size }),
      );
      const reply = answer?.(url.searchParams) ?? { status: 201, body: network("New") };
      // Answered when the test says, so it sees the progress first.
      unanswered.push(() => {
        this.status = reply.status;
        this.responseText = JSON.stringify(reply.body);
        this.onload?.();
      });
    }
  }
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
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
  window.history.pushState({}, "", "/settings/engines/stub");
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

const panel = () =>
  [...container.querySelectorAll("section, [data-slot='card']")].find(
    (element) => element.querySelector("h2")?.textContent === "Networks",
  );
const rowOf = (name: string) =>
  [...(panel()?.querySelectorAll("tr") ?? [])].find((row) => row.textContent?.includes(name));
const buttonIn = (element: Element | undefined, label: string) =>
  [...(element?.querySelectorAll("button") ?? [])].find((b) => b.textContent === label);

const defaultPicker = () =>
  panel()?.querySelector<HTMLSelectElement>('select[name="default-network"]') ?? undefined;
const optionsOf = (select: HTMLSelectElement | undefined) =>
  [...(select?.options ?? [])].map((option) => option.textContent);

/** Choose `value` in `select`, as a person picking it from the list. */
async function choose(select: HTMLSelectElement | undefined, value: string) {
  expect(select).toBeDefined();
  if (!select) return;
  await act(async () => {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await settle();
}

/** Answer the uploads the page has sent, and let it show what came back. */
async function answerUploads() {
  expect(unanswered).not.toEqual([]);
  await act(async () => {
    for (const answer of unanswered.splice(0)) answer();
  });
  await settle();
}

async function chooseAndSubmit(name: string, file: File) {
  const form = [...(panel()?.querySelectorAll("form") ?? [])][0];
  const fileInput = form?.querySelector<HTMLInputElement>('input[name="file"]');
  const nameInput = form?.querySelector<HTMLInputElement>('input[name="name"]');
  expect(form && fileInput && nameInput).toBeTruthy();
  if (!form || !fileInput || !nameInput) return;
  const chosen = new DataTransfer();
  chosen.items.add(file);
  fileInput.files = chosen.files;
  nameInput.value = name;
  await act(async () => form.requestSubmit());
}

describe("the Engine page's Networks", () => {
  it("lists each Network with its default and File missing badges, hash, size and adder", async () => {
    serve(OWNER, [
      network("Main", { is_default: true }),
      network("Lost", { state: "missing" }),
      network("Old", {
        state: "deleted",
        deleted_by: "cyd",
        deleted_at: "2026-02-01T12:00:00Z",
      }),
    ]);

    await openPage();

    const main = rowOf("Main")?.textContent ?? "";
    expect(main).toContain("Default");
    expect(main).toContain("main00000000");
    expect(main).toContain("1.5 KB");
    expect(main).toContain("bea");
    expect(rowOf("Lost")?.textContent).toContain("File missing");
    expect(rowOf("Lost")?.textContent).not.toContain("Default");
  });

  it("shows deleted Networks apart, never offering them as the default", async () => {
    serve(OWNER, [
      network("Main"),
      network("Old", { state: "deleted", deleted_by: "cyd", deleted_at: "2026-02-01T12:00:00Z" }),
    ]);

    await openPage();

    const deleted = panel()?.querySelector("[data-deleted-networks]");
    expect(deleted?.textContent).toContain("Old");
    expect(deleted?.textContent).toContain("Deleted by cyd");
    expect(rowOf("Old")).toBeUndefined();
    expect(optionsOf(defaultPicker())).toEqual(["None", "Main"]);
  });

  it("lets an Owner choose the default from the live Networks, or none", async () => {
    const main = network("Main", { is_default: true });
    const next = network("Next");
    const sent = serve(OWNER, [main, next, network("Lost", { state: "missing" })]);
    await openPage();

    expect(optionsOf(defaultPicker())).toEqual(["None", "Main", "Next"]);
    expect(defaultPicker()?.value).toBe(main.sha256);
    await choose(defaultPicker(), next.sha256);
    await choose(defaultPicker(), "");

    const puts = sent.filter((r) => r.method === "PUT");
    expect(puts.map((r) => r.path)).toEqual([
      "/api/v1/engines/stub/default-network",
      "/api/v1/engines/stub/default-network",
    ]);
    expect(puts.map((r) => r.body)).toEqual([{ sha256: next.sha256 }, { sha256: null }]);
  });

  it("shows a default whose file went missing as chosen, but not choosable again", async () => {
    const lost = network("Lost", { state: "missing", is_default: true });
    serve(OWNER, [lost, network("Next")]);

    await openPage();

    const picker = defaultPicker();
    expect(picker?.value).toBe(lost.sha256);
    expect(optionsOf(picker)).toEqual(["None", "Lost (File missing)", "Next"]);
    expect(
      picker?.querySelector<HTMLOptionElement>(`option[value="${lost.sha256}"]`)?.disabled,
    ).toBe(true);
  });

  it("says why a Network can't become the default", async () => {
    const detail = "Next is deleted or its file is missing, so it can't be the default.";
    const next = network("Next");
    serve(OWNER, [next], undefined, {
      status: 409,
      body: { type: "network-not-live", title: "Conflict", status: 409, detail },
    });
    await openPage();

    await choose(defaultPicker(), next.sha256);

    expect(panel()?.textContent).toContain(detail);
  });

  it("offers other members neither Upload, Delete nor a choice of default", async () => {
    serve({ username: "cy", role: "member", status: "active" }, [network("Next")]);

    await openPage();

    expect(rowOf("Next")).toBeDefined();
    expect(defaultPicker()).toBeUndefined();
    expect(buttonIn(panel(), "Upload Network")).toBeUndefined();
    expect(buttonIn(rowOf("Next"), "Delete")).toBeUndefined();
  });

  it("shows the live tests that use each Network", async () => {
    serve(OWNER, [
      network("Main", {
        in_use_by: [{ id: 12, title: "Bigger net", state: "paused", sides: ["dev", "base"] }],
      }),
    ]);

    await openPage();

    expect(rowOf("Main")?.textContent).toContain("#12 Bigger net (paused, Dev and Base)");
  });

  it("deletes a Network nothing uses once the Owner confirms", async () => {
    const next = network("Next");
    const sent = serve(OWNER, [next]);
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    await openPage();

    await act(async () => buttonIn(rowOf("Next"), "Delete")?.click());
    await settle();

    expect(confirm).toHaveBeenCalledOnce();
    const deletes = sent.filter((r) => r.method === "DELETE").map((r) => r.path);
    expect(deletes).toEqual([`/api/v1/engines/stub/networks/${next.sha256}`]);
  });

  it("shows what keeps a Network in use instead of deleting it", async () => {
    const sent = serve(OWNER, [
      network("Main", {
        is_default: true,
        presets: ["Fast"],
        in_use_by: [{ id: 12, title: "", state: "pending", sides: ["base"] }],
      }),
    ]);
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    await openPage();

    await act(async () => buttonIn(rowOf("Main"), "Delete")?.click());
    await settle();

    const text = panel()?.textContent ?? "";
    expect(text).toContain(
      "Stop the test that uses it, choose another default and choose another Network in Preset Fast before deleting it.",
    );
    expect(confirm).not.toHaveBeenCalled();
    expect(sent.filter((r) => r.method === "DELETE")).toEqual([]);
  });

  it("offers an archived Engine's Owner Delete, but neither Upload nor a choice of default", async () => {
    shownEngine = { ...ENGINE, archived_at: "2026-03-01T12:00:00Z" };
    // Its default and Presets start no tests while it is archived, so they don't block.
    const main = network("Main", { is_default: true, presets: ["Fast"] });
    const sent = serve(OWNER, [main]);
    vi.stubGlobal("confirm", () => true);
    await openPage();

    expect(defaultPicker()).toBeUndefined();
    expect(buttonIn(panel(), "Upload Network")).toBeUndefined();
    await act(async () => buttonIn(rowOf("Main"), "Delete")?.click());
    await settle();

    const deletes = sent.filter((r) => r.method === "DELETE").map((r) => r.path);
    expect(deletes).toEqual([`/api/v1/engines/stub/networks/${main.sha256}`]);
  });

  it("deletes a Network the list still shows in use once nothing uses it", async () => {
    const listed = network("Main", {
      in_use_by: [{ id: 12, title: "", state: "running", sides: ["dev"] }],
    });
    // Test 12 finished after the list was read.
    const sent = serve(OWNER, [listed], undefined, undefined, undefined, [
      { ...listed, in_use_by: [] },
    ]);
    vi.stubGlobal("confirm", () => true);
    await openPage();

    await act(async () => buttonIn(rowOf("Main"), "Delete")?.click());
    await settle();

    const deletes = sent.filter((r) => r.method === "DELETE").map((r) => r.path);
    expect(deletes).toEqual([`/api/v1/engines/stub/networks/${listed.sha256}`]);
  });

  it("says why the instance refused a deletion", async () => {
    // The list was out of date: a test started using the Network since it was read.
    const detail = "Next is used by test 13. Stop it first.";
    serve(OWNER, [network("Next")], undefined, undefined, {
      status: 409,
      body: { type: "network-in-use", title: "Conflict", status: 409, detail },
    });
    vi.stubGlobal("confirm", () => true);
    await openPage();

    await act(async () => buttonIn(rowOf("Next"), "Delete")?.click());
    await settle();

    expect(panel()?.textContent).toContain(detail);
  });

  it("offers approvers Upload and a choice of default on an Engine they don't own", async () => {
    serve({ username: "dee", role: "approver", status: "active" }, [network("Next")]);

    await openPage();

    expect(defaultPicker()).toBeDefined();
    expect(buttonIn(panel(), "Upload Network")).toBeDefined();
  });

  it("uploads the chosen file as the body with its name, showing its progress", async () => {
    const sent = serve(OWNER, []);
    await openPage();
    const file = new File(["weights"], "big.nnue");

    await chooseAndSubmit("Big net", file);

    expect(panel()?.querySelector("progress")?.value).toBe(50);
    await answerUploads();
    const posted = sent.find((r) => r.method === "POST");
    expect(posted?.path).toBe("/api/v1/engines/stub/networks");
    expect(posted?.body).toBe(file);
    expect(Object.fromEntries(posted?.params ?? [])).toEqual({
      name: "Big net",
      filename: "big.nnue",
    });
    expect(panel()?.textContent).toContain("Added New.");
  });

  it("says when the file is already one of the Engine's Networks", async () => {
    serve(OWNER, [], () => ({ status: 200, body: network("Main") }));
    await openPage();

    await chooseAndSubmit("Big net", new File(["weights"], "big.nnue"));
    await answerUploads();

    expect(panel()?.textContent).toContain("This file is already the Network Main");
  });

  it("reports a refused upload in the instance's words", async () => {
    // Stands for every refusal, such as a file over the size cap: the page shows each
    // problem's detail the same way.
    const detail = "The Engine already has a Network called Big net.";
    serve(OWNER, [], () => ({
      status: 409,
      body: { type: "network-name-taken", title: "Conflict", status: 409, detail },
    }));
    await openPage();

    await chooseAndSubmit("Big net", new File(["weights"], "big.nnue"));
    await answerUploads();

    expect(panel()?.textContent).toContain(detail);
  });
});
