// @vitest-environment happy-dom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { InstanceSettings, Invite, User } from "@/api/generated/model";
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

const ADMIN: User = {
  username: "ada",
  role: "admin",
  status: "active",
};

const SETTINGS: InstanceSettings = {
  allow_search_engines: false,
  github_callback_url: "http://plyforge.test/auth/github/callback",
  github_client_id: null,
  github_client_secret_set: false,
  github_sign_in: false,
  max_book_mb: 100,
  max_network_mb: 100,
  open_registration: true,
  pgn_max_mb: null,
  pgn_retention_days: null,
  public_view: false,
};

function makeUser(username: string, status: User["status"] = "active"): User {
  return { ...ADMIN, username, role: "member", status };
}

function makeInvite(id: number): Invite {
  return {
    id,
    role: "member",
    created_at: "2026-01-01T12:00:00Z",
    created_by: `inviter-${id}`,
    expires_at: "2099-01-01T12:00:00Z",
  };
}

async function settle() {
  for (let round = 0; round < 10; round += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

async function openUsersPage() {
  window.history.pushState({}, "", "/settings/users");
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = makeRouter(queryClient);
  await act(async () => {
    root.render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );
  });
  await settle();
}

function buttonNamed(name: string, index = 0): HTMLButtonElement {
  const matches = [...container.querySelectorAll("button")].filter(
    (b) => b.textContent?.trim() === name,
  );
  const found = matches[index];
  if (!found) throw new Error(`No button "${name}" at index ${index}`);
  return found;
}

describe("Users page pagination", () => {
  it("pages through pending users, accounts, and invites", async () => {
    const pending = Array.from({ length: 30 }, (_, n) => makeUser(`pending-${n + 1}`, "pending"));
    const accounts = Array.from({ length: 60 }, (_, n) => makeUser(`member-${n + 1}`, "active"));
    const invites = Array.from({ length: 30 }, (_, n) => makeInvite(30 - n));

    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) => {
        const url = new URL(String(input), "http://plyforge.test");
        if (url.pathname === "/api/v1/me") return Response.json(ADMIN);
        if (url.pathname === "/api/v1/instance-settings") return Response.json(SETTINGS);
        if (url.pathname === "/api/v1/users") {
          const statuses = url.searchParams.getAll("status");
          return pagedResponse(url, statuses.includes("pending") ? pending : accounts);
        }
        if (url.pathname === "/api/v1/invites") return pagedResponse(url, invites);
        return Response.json({ title: "Not Found", status: 404 }, { status: 404 });
      }),
    );

    await openUsersPage();

    // First pages are shown with their pagers.
    expect(container.textContent).toContain("pending-1");
    expect(container.textContent).not.toContain("pending-26");
    expect(container.textContent).toContain("1–25 of 30");

    expect(container.textContent).toContain("member-1");
    expect(container.textContent).not.toContain("member-51");
    expect(container.textContent).toContain("1–50 of 60");

    expect(container.textContent).toContain("inviter-30");
    expect(container.textContent).not.toContain("inviter-5");

    // Advance Pending (first "Next"), Accounts (second "Next"), and Invites ("Older").
    await act(async () => buttonNamed("Next", 0).click());
    await act(async () => buttonNamed("Next", 1).click());
    await act(async () => buttonNamed("Older").click());
    await settle();

    expect(container.textContent).toContain("pending-26");
    expect(container.textContent).toContain("26–30 of 30");
    expect(container.textContent).toContain("member-51");
    expect(container.textContent).toContain("51–60 of 60");
    expect(container.textContent).toContain("inviter-5");
  });
});
