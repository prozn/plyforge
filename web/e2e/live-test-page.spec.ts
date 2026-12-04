import { type APIRequestContext, expect, type Page, request, test } from "@playwright/test";
import { signIn } from "./admin";
import { CSRF, createTest } from "./fixtures";

type Batch = { id: number; test_id: number; pair_start: number; concurrency: number };
// The stub engine's bench on `main`, which both sides of the test play.
const STUB_BENCH = 1234567;
// The Elo line's colour in TestCharts.tsx.
const ELO_COLOUR: [number, number, number] = [14, 165, 233];

/** A worker that speaks the protocol by hand, so the test decides when it reports. */
async function fakeWorker(baseURL: string, token: string): Promise<APIRequestContext> {
  const worker = await request.newContext({
    baseURL,
    extraHTTPHeaders: {
      Authorization: `Bearer ${token}`,
      "X-Plyforge-Worker-Id": crypto.randomUUID(),
      "X-Plyforge-Protocol-Version": "10",
    },
  });
  const hello = await worker.post("/worker/hello", {
    data: {
      name: "e2e-fake",
      version: "0.0.0",
      capabilities: {
        os: "linux",
        arch: "x86_64",
        threads: 1,
        tools: { git: "2.53.0", make: "4.4.1", gcc: "15.2.0" },
      },
    },
  });
  await expect(hello).toBeOK();
  return worker;
}

/** Benches the Batch as a worker does before playing it, at the stub's bench and 1M nps. */
async function bench(worker: APIRequestContext, batch: Batch) {
  const slots = (value: number) => Array.from({ length: batch.concurrency }, () => value);
  const result = { nodes: slots(STUB_BENCH), nps: slots(1_000_000) };
  const reply = await worker.post(`/worker/batch/${batch.id}/bench`, {
    data: { dev: result, base: result },
  });
  expect(reply.ok()).toBe(true);
  expect((await reply.json()).action).toBe("play");
}

/** A cumulative report of the Batch's first `pairs` pairs: Dev wins one game of each. */
function report(batch: Batch, pairs: number) {
  const last = batch.pair_start + pairs - 1;
  return {
    finished: `${batch.pair_start}-${last}`,
    pentanomial: [0, 0, 0, pairs, 0],
    wins: pairs,
    losses: 0,
    draws: pairs,
    endings: { normal: 2 * pairs },
  };
}

/**
 * A Batch of the given test. The oldest test with free pairs gets each Batch, and
 * other specs leave tests behind, so take Batches until one is of this test.
 */
async function batchOf(worker: APIRequestContext, testId: number): Promise<Batch> {
  for (let attempt = 0; attempt < 50; attempt++) {
    const batch: Batch | null = (await (await worker.post("/worker/batch")).json()).batch;
    if (batch === null) break;
    if (batch.test_id === testId) return batch;
  }
  throw new Error(`the worker was never offered a Batch of test ${testId}`);
}

/** How many solid pixels of the Elo line's colour the Elo chart's canvas holds. */
function eloPixels(page: Page): Promise<number> {
  return page
    .getByTestId("elo-chart")
    .locator("canvas")
    .evaluate((canvas, [r, g, b]) => {
      if (!(canvas instanceof HTMLCanvasElement)) return 0;
      const context = canvas.getContext("2d");
      if (!context) return 0;
      const { data } = context.getImageData(0, 0, canvas.width, canvas.height);
      let count = 0;
      for (let i = 0; i < data.length; i += 4) {
        const close = (at: number, want: number) => Math.abs((data[at] ?? 0) - want) < 8;
        if ((data[i + 3] ?? 0) > 200 && close(i, r) && close(i + 1, g) && close(i + 2, b)) count++;
      }
      return count;
    }, ELO_COLOUR);
}

test("the test page updates live as a worker reports", async ({ page, baseURL }) => {
  if (!baseURL) throw new Error("no baseURL; run `just e2e`");
  await signIn(page);
  const testId = await createTest(page);
  const token = await page.request.post("/api/v1/worker-tokens", {
    headers: CSRF,
    data: { label: "e2e" },
  });
  const worker = await fakeWorker(baseURL, (await token.json()).token);

  const batch = await batchOf(worker, testId);
  await bench(worker, batch);
  await page.goto(`/tests/${testId}`);
  await expect(page.getByTestId("test-state")).toHaveText("Running");
  await expect(page.getByTestId("elo-chart")).toHaveAttribute("data-points", "0");
  expect(await eloPixels(page)).toBe(0);
  // Lost on a reload, so it shows the page updated in place.
  await page.evaluate(() => document.body.setAttribute("data-loaded-once", "yes"));

  expect(
    (await worker.post(`/worker/batch/${batch.id}/report`, { data: report(batch, 2) })).ok(),
  ).toBe(true);
  await expect(page.getByTestId("test-stats")).toContainText("Pairs: 2");
  await expect(page.getByTestId("test-stats")).toContainText("Ptnml(0-2): [0, 0, 0, 2, 0]");
  await expect(page.getByTestId("elo-chart")).toHaveAttribute("data-points", "1");
  // The workers table, which events don't carry, is refetched as the test changes.
  await expect(page.getByTestId("test-workers")).toContainText("e2e-fake");
  // One point makes no line; it must still be drawn.
  await expect.poll(() => eloPixels(page)).toBeGreaterThan(0);
  const onePoint = await eloPixels(page);

  expect(
    (await worker.post(`/worker/batch/${batch.id}/report`, { data: report(batch, 5) })).ok(),
  ).toBe(true);
  await expect(page.getByTestId("test-stats")).toContainText("Pairs: 5");
  await expect(page.getByTestId("elo-chart")).toHaveAttribute("data-points", "2");
  // Now a line from the first point to the second.
  await expect.poll(() => eloPixels(page)).toBeGreaterThan(onePoint);
  await expect(page.locator("body")).toHaveAttribute("data-loaded-once", "yes");
  await worker.dispose();
});
