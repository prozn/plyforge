// @vitest-environment happy-dom
import { act } from "react";
import { describe, expect, it, vi } from "vitest";
import type { AuditEntry, DatagenBlock, DatagenRun, User } from "@/api/generated/model";
import { makeRun } from "@/testing/datagen";
import { container, unmount } from "@/testing/dom";
import { openPath, settle } from "@/testing/page";

const MEMBER: User = {
  username: "bea",
  role: "member",
  status: "active",
  datagen_permission: false,
};

const BLOCK: DatagenBlock = {
  worker_id: "0b7c9a52-5d0e-4c8e-9a43-0f1d2b3c4d5e",
  worker: "box",
  owner: "cy",
  reason: "chunk_invalid",
  expected: null,
  reported: null,
  detail: "Chunk 0: The file is empty.",
  file: null,
  since: "2026-01-01T12:00:00Z",
};

const CREATED: AuditEntry = {
  id: 1,
  at: "2026-01-01T12:00:00Z",
  actor: "ada",
  token_label: null,
  action: "datagen_run.created",
  subject_type: "datagen_run",
  subject_id: "7",
  subject_label: "stub main",
  details: { target_positions: 1_000_000, priority: 0, throughput: 100 },
};

/** The instance as the run's page sees it, to a visitor when `me` is null. Returns what
 * sends an event to the page. */
function serve(run: DatagenRun, me: User | null = MEMBER) {
  let hear: ((message: MessageEvent<string>) => void) | null = null;
  vi.stubGlobal(
    "EventSource",
    class {
      set onmessage(handler: (message: MessageEvent<string>) => void) {
        hear = handler;
      }
      close() {}
    },
  );
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const url = new URL(String(input), "http://plyforge.test");
      if (url.pathname === "/api/v1/me") {
        return me
          ? Response.json(me)
          : Response.json({ title: "Unauthorized", status: 401 }, { status: 401 });
      }
      if (url.pathname === "/api/v1/instance/public-view") {
        return Response.json({ open_registration: false });
      }
      if (url.pathname === "/api/v1/datagen-runs/7") return Response.json(run);
      if (
        init?.method === "POST" &&
        url.pathname === `/api/v1/datagen-runs/7/workers/${BLOCK.worker_id}/retry`
      ) {
        return Response.json({ ...run, blocks: [] });
      }
      if (init?.method === "POST" && url.pathname === "/api/v1/datagen-runs/7/pause") {
        return Response.json({ ...run, state: "paused", actions: ["resume"] });
      }
      if (init?.method === "PATCH" && url.pathname === "/api/v1/datagen-runs/7") {
        return Response.json({ ...run, ...JSON.parse(String(init.body)) });
      }
      if (init?.method === "DELETE" && url.pathname === "/api/v1/datagen-runs/7/training-data") {
        return Response.json({ ...run, data_bytes: 0, data_deleted: true, actions: [] });
      }
      if (url.pathname === "/api/v1/datagen-runs/7/audit") {
        return Response.json({ items: [CREATED], total: 1, limit: 25, offset: 0 });
      }
      return Response.json({ title: "Not Found", status: 404 }, { status: 404 });
    }),
  );
  return async (event: unknown) => {
    await act(async () => hear?.(new MessageEvent("message", { data: JSON.stringify(event) })));
    await settle();
  };
}

const stat = (name: string) =>
  container.querySelector(`[data-testid="datagen-${name}"] dd`)?.textContent;
const blocks = () => container.querySelector('[data-testid="datagen-blocks"]');
const download = () => container.querySelector('[data-testid="download-training-data"]');

const actions = () => [
  ...container.querySelectorAll<HTMLButtonElement>('[data-testid="datagen-actions"] button'),
];
const labels = () => actions().map((button) => button.textContent);
const history = () =>
  container.querySelector<HTMLDetailsElement>('[data-testid="datagen-history"]');
const form = () => container.querySelector<HTMLFormElement>('[aria-label="Edit Datagen run"]');
async function press(label: string) {
  await act(async () =>
    actions()
      .find((button) => button.textContent === label)
      ?.click(),
  );
  await settle();
}

describe("a Datagen run's controls", () => {
  it("let its author pause it", async () => {
    serve(makeRun({ author: "bea" }), { ...MEMBER, datagen_permission: true });
    await openPath("/datagen/7");
    expect(labels()).toEqual(["Pause", "Edit", "Finish", "Cancel"]);

    await press("Pause");

    expect(container.querySelector('[data-testid="test-state"]')?.textContent).toBe("Paused");
    expect(labels()).toEqual(["Resume"]);
  });

  it("come with why the instance paused the run, until it is resumed", async () => {
    const why = () => container.querySelector('[data-testid="datagen-pause-reason"]')?.textContent;
    const paused = makeRun({ state: "paused", pause_reason: "training_data_cap" });
    const send = serve(paused);
    await openPath("/datagen/7");
    expect(why()).toContain("Training data cap reached");

    const resumed = { ...paused, state: "pending", pause_reason: null };
    await send({ type: "datagen_run.updated", run: resumed });
    expect(why()).toBeUndefined();
  });

  it("are hidden from a member with no say over the run, and from visitors", async () => {
    serve(makeRun());
    await openPath("/datagen/7");
    expect(actions()).toEqual([]);
    expect(history()).not.toBeNull();

    serve(makeRun({ actions: [] }), null);
    await openPath("/datagen/7");
    expect(actions()).toEqual([]);
    expect(history()).toBeNull();
  });

  it("let an author without the datagen permission lower the target but not resume", async () => {
    const paused = makeRun({ author: "bea", state: "paused", actions: ["resume", "edit"] });
    serve(paused);
    await openPath("/datagen/7");
    expect(labels()).toEqual(["Edit"]);
    await press("Edit");
    expect(form()?.textContent).toContain("Raising it needs the datagen permission");

    unmount();
    serve(paused, { ...MEMBER, datagen_permission: true });
    await openPath("/datagen/7");
    expect(labels()).toEqual(["Resume", "Edit"]);
    await press("Edit");
    expect(form()?.textContent).not.toContain("Raising it needs");
  });

  it("let only approvers edit the scheduling", async () => {
    serve(makeRun({ author: "bea" }));
    await openPath("/datagen/7");
    await press("Edit");
    expect(form()?.querySelector('[name="extra_args"]')).not.toBeNull();
    expect(form()?.querySelector('[name="priority"]')).toBeNull();

    serve(makeRun(), { ...MEMBER, role: "approver" });
    await openPath("/datagen/7");
    await press("Edit");
    expect(form()?.querySelector('[name="priority"]')).not.toBeNull();
  });

  it("save an edit without the scheduling its author may not set", async () => {
    serve(makeRun({ author: "bea", extra_args: "--nodes 5000" }));
    await openPath("/datagen/7");
    await press("Edit");

    await act(async () => form()?.requestSubmit());
    await settle();

    const sent = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(JSON.parse(String(sent?.[1]?.body))).toEqual({
      target_positions: 1_000_000,
      extra_args: "--nodes 5000",
    });
    expect(form()).toBeNull();
  });

  it("warn that a target the run has already reached finishes it", async () => {
    serve(makeRun({ author: "bea", target_positions: 68_000 }));
    await openPath("/datagen/7");

    await press("Edit");

    expect(form()?.textContent).toContain(
      "The run already has 68,400 positions, so saving finishes it.",
    );
  });
});

describe("deleting a Datagen run's Training data", () => {
  const ended = makeRun({ author: "bea", state: "finished", actions: ["delete_training_data"] });

  it("asks first, then shows it is gone", async () => {
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    serve(ended);
    await openPath("/datagen/7");
    expect(labels()).toEqual(["Delete Training data"]);

    await press("Delete Training data");
    expect(confirm).toHaveBeenCalledOnce();
    expect(download()).not.toBeNull();

    confirm.mockReturnValue(true);
    await press("Delete Training data");
    expect(download()).toBeNull();
    expect(actions()).toEqual([]);
    expect(stat("data-size")).toBe("Deleted");
    expect(stat("positions")).toContain("68,400");
  });

  it("is not offered to a member with no say over the run", async () => {
    serve({ ...ended, author: "ada" });
    await openPath("/datagen/7");
    expect(actions()).toEqual([]);
    expect(download()).not.toBeNull();
  });
});

describe("a Datagen run's page", () => {
  it("shows the run's History once opened", async () => {
    serve(makeRun());
    await openPath("/datagen/7");
    expect(history()?.textContent).not.toContain("Datagen run created");

    await act(async () => {
      const details = history();
      if (details) details.open = true;
      details?.dispatchEvent(new Event("toggle"));
    });
    await settle();

    expect(history()?.textContent).toContain("Datagen run created");
    expect(history()?.textContent).toContain("Target 1,000,000 positions");
  });

  it("shows how far the run is and offers its Training data", async () => {
    serve(makeRun());

    await openPath("/datagen/7");

    expect(stat("positions")).toBe("68,4006.8% of 1,000,000");
    expect(stat("games")).toBe("500in 2 Chunks");
    expect(stat("data-size")).toBe("288 KB");
    expect(stat("positions-per-game")).toBe("136.8");
    expect(stat("eta")).toBe("2h 1m1 worker playing");
    expect(download()?.getAttribute("href")).toBe("/api/v1/datagen-runs/7/training-data");
  });

  it("moves on as Chunks arrive", async () => {
    const send = serve(makeRun({ chunks: 0, games: 0, positions: 0, data_bytes: 0 }));
    await openPath("/datagen/7");
    expect(stat("positions-per-game")).toBe("–");
    expect(download()).toBeNull();

    await send({ type: "datagen_run.updated", run: makeRun() });

    expect(stat("positions-per-game")).toBe("136.8");
    expect(download()).not.toBeNull();
  });

  it("shows a visitor the run without its download", async () => {
    serve(makeRun(), null);

    await openPath("/datagen/7");

    expect(stat("data-size")).toBe("288 KB");
    expect(download()).toBeNull();
  });

  it("lets an approver retry a Blocked worker", async () => {
    serve(makeRun({ blocks: [BLOCK] }), { ...MEMBER, role: "approver" });
    await openPath("/datagen/7");
    expect(blocks()?.textContent).toContain("Failed the checks: Chunk 0: The file is empty.");

    await act(async () => blocks()?.querySelector("button")?.click());
    await settle();

    expect(blocks()).toBeNull();
  });

  it("offers no Retry to a member with no say over the run", async () => {
    serve(makeRun({ blocks: [BLOCK] }));

    await openPath("/datagen/7");

    expect(blocks()).not.toBeNull();
    expect(blocks()?.querySelector("button")).toBeNull();
  });

  it("says when there is no such run", async () => {
    serve(makeRun());

    await openPath("/datagen/8");

    expect(container.textContent).toContain("There is no Datagen run #8.");
  });
});
