// @vitest-environment happy-dom
import { act } from "react";
import { describe, expect, it, vi } from "vitest";
import type { InstanceSettings, InstanceStorage, User } from "@/api/generated/model";
import { container } from "@/testing/dom";
import { openPath, settle } from "@/testing/page";

const ADMIN: User = { username: "ada", role: "admin", status: "active", datagen_permission: false };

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
  training_data_retention_days: null,
  training_data_max_mb: null,
  training_data_cap_mb: 20480,
};

const NONE = { bytes: 0, orphaned_files: 0, orphaned_bytes: 0 };
const GB = 1024 ** 3;
const DISK = { total_bytes: 100 * GB, free_bytes: 60 * GB };

interface Sent {
  method: string;
  path: string;
  body: unknown;
}

/**
 * The instance as the Storage page sees it: storage answers with each of `storages` in
 * turn, the last one from then on, or fails when there is none. Returns what the page sent.
 */
function serve(storages: InstanceStorage[], initial: InstanceSettings = SETTINGS): Sent[] {
  const sent: Sent[] = [];
  let settings = initial;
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
      return Response.json({ title: "Not Found", status: 404 }, { status: 404 });
    }),
  );
  return sent;
}

async function openPage() {
  await openPath("/settings/storage");
}

/** The card headed `title`. */
const section = (title: string) =>
  [...container.querySelectorAll("h2")]
    .find((heading) => heading.textContent === title)
    ?.closest("[data-slot='card']");

function typeInto(name: string, value: string) {
  const input = container.querySelector<HTMLInputElement>(`input[name='${name}']`);
  if (!input) throw new Error(`no ${name} input`);
  input.value = value;
}

describe("Storage", () => {
  it("shows the free space, each kind's total and the orphaned files of every kind", async () => {
    serve([
      {
        books: { bytes: 1536, orphaned_files: 2, orphaned_bytes: 2048 },
        networks: { bytes: 3 * 1024 * 1024, orphaned_files: 0, orphaned_bytes: 0 },
        pgns: { ...NONE, orphaned_files: 1, orphaned_bytes: 1024 },
        disk: DISK,
      },
    ]);

    await openPage();

    const storage = section("Free disk space")?.textContent ?? "";
    expect(storage).toContain("60 GB of 100 GB");
    expect(storage).not.toContain("running low");
    expect(storage).toContain("Books");
    expect(storage).toContain("1.5 KB");
    expect(storage).toContain("3 MB");
    expect(storage).toContain("0 B");
    expect(storage).toContain("3 orphaned files, 3 KB");
  });

  it("says when free space is under a tenth of the disk", async () => {
    serve([
      {
        books: NONE,
        networks: NONE,
        pgns: NONE,
        disk: { total_bytes: 100 * GB, free_bytes: 9 * GB },
      },
    ]);

    await openPage();

    expect(section("Free disk space")?.textContent).toContain("running low");
  });

  it("saves both upload limits and shows the totals again, which saving may change", async () => {
    const before = { books: NONE, networks: NONE, pgns: { ...NONE, bytes: 2048 }, disk: DISK };
    const after = { books: NONE, networks: NONE, pgns: NONE, disk: DISK };
    const sent = serve([before, after]);
    await openPage();

    typeInto("max_book_mb", "100");
    typeInto("max_network_mb", "200");
    const form = section("Upload limits")?.querySelector("form");
    await act(async () => form?.requestSubmit());
    await settle();

    const patches = sent.filter((request) => request.method === "PATCH");
    expect(patches.map((request) => request.body)).toEqual([
      { max_book_mb: 100, max_network_mb: 200 },
    ]);
    expect(section("Free disk space")?.textContent).not.toContain("2 KB");
  });

  it("asks before a retention limit is added or lowered, which deletes PGNs at once", async () => {
    const stored = { books: NONE, networks: NONE, pgns: NONE, disk: DISK };
    const sent = serve([stored], { ...SETTINGS, pgn_retention_days: 30 });
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    await openPage();
    const form = section("PGN retention")?.querySelector("form");

    typeInto("pgn_max_mb", "100");
    await act(async () => form?.requestSubmit());
    await settle();
    // Raising the age limit and removing the size limit delete nothing, so they don't ask.
    typeInto("pgn_max_mb", "");
    typeInto("pgn_retention_days", "60");
    await act(async () => form?.requestSubmit());
    await settle();

    expect(confirm).toHaveBeenCalledTimes(1);
    const patches = sent.filter((request) => request.method === "PATCH");
    expect(patches.map((request) => request.body)).toEqual([
      { pgn_retention_days: 60, pgn_max_mb: null },
    ]);
  });

  it("shows the Training data cap, and asks before a limit deletes any but not to change it", async () => {
    const stored = { books: NONE, networks: NONE, pgns: NONE, disk: DISK };
    const sent = serve([stored]);
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    await openPage();
    const card = section("Training data retention");
    const form = card?.querySelector("form");
    const cap = container.querySelector<HTMLInputElement>("input[name='training_data_cap_mb']");
    expect(cap?.value).toBe("20480");
    expect(card?.textContent).toContain("= 20 GB");

    typeInto("training_data_retention_days", "30");
    await act(async () => form?.requestSubmit());
    await settle();
    typeInto("training_data_retention_days", "");
    typeInto("training_data_cap_mb", "1000");
    await act(async () => form?.requestSubmit());
    await settle();

    expect(confirm).toHaveBeenCalledTimes(1);
    const patches = sent.filter((request) => request.method === "PATCH");
    expect(patches.map((request) => request.body)).toEqual([
      {
        training_data_retention_days: null,
        training_data_max_mb: null,
        training_data_cap_mb: 1000,
      },
    ]);
  });

  it("keeps the upload limits when the totals can't be read", async () => {
    serve([]);

    await openPage();

    expect(container.querySelector("input[name='max_book_mb']")).not.toBeNull();
    expect(container.querySelector("input[name='max_network_mb']")).not.toBeNull();
  });
});
