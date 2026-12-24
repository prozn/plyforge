// @vitest-environment happy-dom
import { act } from "react";
import { describe, expect, it, vi } from "vitest";
import type { Engine, Network, User } from "@/api/generated/model";
import { pagedResponse } from "@/api/pagedResponse";
import { makeProfile, makeRun } from "@/testing/datagen";
import { container } from "@/testing/dom";
import { openPath, settle } from "@/testing/page";

const APPROVER: User = {
  username: "vic",
  role: "approver",
  status: "active",
  datagen_permission: false,
};

const ENGINE: Engine = {
  slug: "stub",
  name: "Stub",
  repo_url: "https://example.test/stub.git",
  default_base_ref: "main",
  reference_nps: 1_000_000,
  datagen_command: "{exe} datagen {games} {out} {seed} {extra}",
  datagen_extra_args: "--nodes 5000",
  datagen_build_profile: "datagen",
  build_profiles: [
    makeProfile("default"),
    makeProfile("datagen"),
    makeProfile("classical", { network_make_variable: null }),
  ],
  presets: [],
  owners: ["bea"],
  forks: [],
  credential_set_at: null,
  archived_at: null,
  tests: { total: 0, queued: 0, running: 0, last_created_at: null },
};

const NETWORK: Network = {
  added_at: "2026-01-01T12:00:00Z",
  added_by: "bea",
  deleted_at: null,
  deleted_by: null,
  filename: null,
  in_use_by: [],
  is_default: true,
  name: "Main",
  presets: [],
  sha256: "b".repeat(64),
  size: 1024,
  state: "live",
};

/** The instance as the form sees it. Returns the bodies it posted. */
function serve(engines: Engine[], me: User = APPROVER, networks = [NETWORK]): unknown[] {
  const posted: unknown[] = [];
  vi.stubGlobal(
    "EventSource",
    class {
      close() {}
    },
  );
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const url = new URL(String(input), "http://plyforge.test");
      if (url.pathname === "/api/v1/me") return Response.json(me);
      if (url.pathname === "/api/v1/engines") return pagedResponse(url, engines);
      if (url.pathname === "/api/v1/engines/stub/networks") return pagedResponse(url, networks);
      if (url.pathname === "/api/v1/datagen-runs/7") return Response.json(makeRun());
      if (url.pathname === "/api/v1/datagen-runs" && init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return Response.json(makeRun(), { status: 201 });
      }
      if (url.pathname === "/api/v1/datagen-runs") return pagedResponse(url, [makeRun()]);
      return Response.json({ title: "Not Found", status: 404 }, { status: 404 });
    }),
  );
  return posted;
}

/** The form control under `label`. */
function control(label: string): HTMLInputElement | HTMLSelectElement {
  const found = [...container.querySelectorAll("label")].find((l) => l.textContent === label);
  const element = found && document.getElementById(found.htmlFor);
  if (element instanceof HTMLInputElement || element instanceof HTMLSelectElement) return element;
  throw new Error(`no field is labelled ${label}`);
}

/** Types or picks `value`, as React hears it. */
async function fill(label: string, value: string) {
  const element = control(label);
  const prototype =
    element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
  await act(async () => {
    Object.getOwnPropertyDescriptor(prototype, "value")?.set?.call(element, value);
    const type = element instanceof HTMLSelectElement ? "change" : "input";
    element.dispatchEvent(new Event(type, { bubbles: true }));
  });
}

async function submit() {
  await act(async () => container.querySelector("form")?.requestSubmit());
  await settle();
}

describe("the new Datagen run form", () => {
  it("starts from the Engine's datagen settings, leaving the server its defaults", async () => {
    const posted = serve([ENGINE]);
    await openPath("/datagen/new");
    expect(control("Build profile").value).toBe("datagen");
    expect(control("Network").value).toBe(NETWORK.sha256);

    await fill("Revision", "main");
    await fill("Target positions", "500M");
    await submit();

    expect(posted).toEqual([
      {
        engine: "stub",
        ref: "main",
        target_positions: 500_000_000,
        games_per_chunk: 250,
        extra_args: "--nodes 5000",
        priority: 0,
        throughput: 100,
      },
    ]);
    expect(window.location.pathname).toBe("/datagen/7");
  });

  it("sends what was picked instead, no Network included", async () => {
    const posted = serve([ENGINE]);
    await openPath("/datagen/new");

    await fill("Revision", "main");
    await fill("Bench", "42");
    await fill("Build profile", "default");
    await fill("Network", "");
    await fill("Target positions", "1000");
    await fill("Priority", "-5");
    await fill("Throughput", "50");
    await submit();

    expect(posted).toEqual([
      expect.objectContaining({
        bench: 42,
        build_profile: "default",
        network: null,
        priority: -5,
        throughput: 50,
      }),
    ]);
  });

  it("gives no Network to a Build profile that takes none", async () => {
    const posted = serve([ENGINE]);
    await openPath("/datagen/new");

    await fill("Network", NETWORK.sha256);
    await fill("Build profile", "classical");
    expect(control("Network").disabled).toBe(true);
    await fill("Revision", "main");
    await fill("Target positions", "1000");
    await submit();

    expect(posted).toHaveLength(1);
    expect(posted[0]).not.toHaveProperty("network");
  });

  it("shows a default Network whose file is missing, so another can be picked", async () => {
    const posted = serve([ENGINE], APPROVER, [{ ...NETWORK, state: "missing" }]);
    await openPath("/datagen/new");
    const network = control("Network");
    expect(network.value).toBe(NETWORK.sha256);
    expect(network.textContent).toContain("File missing");

    await fill("Network", "");
    await fill("Revision", "main");
    await fill("Target positions", "1000");
    await submit();

    expect(posted).toEqual([expect.objectContaining({ network: null })]);
  });

  it("can't be sent while it doesn't know the Engine's Networks", async () => {
    // Its Networks aren't found.
    serve([{ ...ENGINE, slug: "other" }]);

    await openPath("/datagen/new");

    const create = [...container.querySelectorAll("button")].find(
      (b) => b.textContent === "Create Datagen run",
    );
    expect(create?.disabled).toBe(true);
    expect(container.textContent).toContain("Couldn't load the Engine's Networks");
  });

  it("sends nothing until the target is a number", async () => {
    const posted = serve([ENGINE]);
    await openPath("/datagen/new");

    await fill("Revision", "main");
    await fill("Target positions", "lots");
    await submit();

    expect(posted).toEqual([]);
    expect(container.textContent).toContain("Type a number, such as 500M");
  });

  it("offers no Engine without a datagen command", async () => {
    serve([{ ...ENGINE, slug: "old", name: "Old", datagen_command: null }, ENGINE]);
    await openPath("/datagen/new");

    expect(control("Engine").value).toBe("stub");
    const old = container.querySelector<HTMLOptionElement>('option[value="old"]');
    expect(old?.disabled).toBe(true);
    expect(old?.textContent).toBe("Old (no datagen command)");
  });

  it("is open to a member with the permission, but not its scheduling", async () => {
    const member: User = { ...APPROVER, role: "member", datagen_permission: true };
    const posted = serve([ENGINE], member);
    await openPath("/datagen");
    const link = [...container.querySelectorAll("a")].find(
      (a) => a.textContent === "New Datagen run",
    );
    await act(async () => link?.click());
    await settle();
    expect(container.textContent).not.toContain("Priority");
    expect(container.textContent).not.toContain("Throughput");

    await fill("Revision", "main");
    await fill("Target positions", "1000");
    await submit();

    expect(posted).toHaveLength(1);
    expect(posted[0]).not.toHaveProperty("priority");
    expect(posted[0]).not.toHaveProperty("throughput");
  });

  it("is closed to members who may not create one, who see no link to it", async () => {
    serve([ENGINE], { ...APPROVER, role: "member" });

    await openPath("/datagen/new");

    expect(window.location.pathname).toBe("/datagen");
    expect(container.textContent).toContain("#7");
    expect(container.textContent).not.toContain("New Datagen run");
  });
});
