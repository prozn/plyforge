// @vitest-environment happy-dom
import { act } from "react";
import { describe, expect, it, vi } from "vitest";
import type { DatagenBlock, DatagenRun, User } from "@/api/generated/model";
import { makeRun } from "@/testing/datagen";
import { container } from "@/testing/dom";
import { openPath, settle } from "@/testing/page";

const MEMBER: User = { username: "bea", role: "member", status: "active" };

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

describe("a Datagen run's page", () => {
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
