import { type APIRequestContext, expect, type Page, request, test } from "@playwright/test";
import { signIn } from "./admin";
import { CSRF, createTest } from "./fixtures";

type Perturbation = {
  id: number;
  pair_start: number;
  pair_count: number;
  parameters: { name: string; sign: number }[];
};
type Batch = {
  id: number;
  test_id: number;
  pair_start: number;
  concurrency: number;
  perturbation: Perturbation | null;
};
// The stub engine's bench on `main`, which both sides of the test play.
const STUB_BENCH = 1234567;
type Rgb = [number, number, number];
// The first SPSA parameter's line: PALETTE[0] in TestCharts.tsx.
const FIRST_PARAMETER: Rgb = [14, 165, 233];

/** A worker that speaks the protocol by hand, so the test decides when it reports. */
async function fakeWorker(baseURL: string, token: string): Promise<APIRequestContext> {
  const worker = await request.newContext({
    baseURL,
    extraHTTPHeaders: {
      Authorization: `Bearer ${token}`,
      "X-Plyforge-Worker-Id": crypto.randomUUID(),
      // PROTOCOL_VERSION in protocol/src/plyforge_protocol/__init__.py.
      "X-Plyforge-Protocol-Version": "20",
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
    const offer = await worker.post("/worker/batch", {
      data: { free: { threads: 1 }, playing: [] },
    });
    const batch: Batch | null = (await offer.json()).batch;
    if (batch === null) break;
    if (batch.test_id === testId) return batch;
  }
  throw new Error(`the worker was never offered a Batch of test ${testId}`);
}

/** How many solid pixels of `colour` the canvas of the chart `testId` holds. */
function pixelsOf(page: Page, testId: string, colour: Rgb): Promise<number> {
  return page
    .getByTestId(testId)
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
    }, colour);
}

/**
 * The Elo line's colour: the theme's --positive once Dev is ahead, --negative once
 * behind, and --foreground until then, by the significance the chart says it shows.
 */
async function eloLine(page: Page): Promise<Rgb> {
  const significance = await page.getByTestId("elo-chart").getAttribute("data-significance");
  const token =
    significance === "positive"
      ? "--positive"
      : significance === "negative"
        ? "--negative"
        : "--foreground";
  const hex = await page.evaluate(
    (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim(),
    token,
  );
  if (!/^#[0-9a-f]{6}$/i.test(hex)) throw new Error(`${token} is not a hex colour: ${hex}`);
  const value = Number.parseInt(hex.slice(1), 16);
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255];
}

/** How many solid pixels of the Elo line's colour the Elo chart's canvas holds. */
async function eloPixels(page: Page): Promise<number> {
  return pixelsOf(page, "elo-chart", await eloLine(page));
}

/** The SPSA chart's canvas as an image, to tell when it has been drawn anew. */
function spsaImage(page: Page): Promise<string> {
  return page
    .getByTestId("spsa-chart")
    .locator("canvas")
    .evaluate((canvas) => (canvas instanceof HTMLCanvasElement ? canvas.toDataURL() : ""));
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

/** A cumulative report of whole Perturbations, Dev winning every pair of each. */
function perturbationsReport(perturbations: Perturbation[]) {
  const results = perturbations.map((p) => ({
    id: p.id,
    signs: Object.fromEntries(p.parameters.map(({ name, sign }) => [name, sign])),
    pentanomial: [0, 0, 0, 0, p.pair_count],
    wins: 2 * p.pair_count,
    losses: 0,
    draws: 0,
  }));
  const finished = perturbations.flatMap((p) =>
    Array.from({ length: p.pair_count }, (_, i) => p.pair_start + i),
  );
  const pairs = finished.length;
  return {
    finished: finished.join(","),
    pentanomial: [0, 0, 0, 0, pairs],
    wins: 2 * pairs,
    losses: 0,
    draws: 0,
    endings: { normal: 2 * pairs },
    perturbations: results,
  };
}

test("an SPSA test's page follows its Iterations and parameters live", async ({
  page,
  baseURL,
}) => {
  if (!baseURL) throw new Error("no baseURL; run `just e2e`");
  await signIn(page);
  const testId = await createTest(page, {
    type: "spsa",
    overrides: {
      tc: "10+0.1",
      iterations: 100,
      pairs_per_perturbation: 2,
      parameters: [
        { name: "Aggression", kind: "int", start: 100, min: 0, max: 200, c_end: 10, r_end: 0.002 },
        // Its r_end differs from Aggression's, so their normalised lines never coincide
        // and Scale, drawn last, can't hide Aggression's.
        { name: "Scale", kind: "float", start: 1, min: 0.5, max: 1.5, c_end: 0.05, r_end: 0.004 },
      ],
    },
  });
  const token = await page.request.post("/api/v1/worker-tokens", {
    headers: CSRF,
    data: { label: "e2e-spsa" },
  });
  const worker = await fakeWorker(baseURL, (await token.json()).token);

  const batch = await batchOf(worker, testId);
  await bench(worker, batch);
  await page.goto(`/tests/${testId}`);
  await expect(page.getByTestId("test-stats")).toContainText("Iterations: 0 of 100");
  const table = page.getByTestId("spsa-parameter-table");
  await expect(table.getByRole("row", { name: /Aggression/ })).toContainText("100");
  await page.evaluate(() => document.body.setAttribute("data-loaded-once", "yes"));

  const first = batch.perturbation;
  if (!first) throw new Error("the Batch has no Perturbation");
  const reportOf = (perturbations: Perturbation[]) =>
    worker.post(`/worker/batch/${batch.id}/report`, { data: perturbationsReport(perturbations) });
  const reply = await reportOf([first]);
  expect(reply.ok()).toBe(true);
  const second: Perturbation | null = (await reply.json()).perturbation;
  if (!second) throw new Error("the Batch has no second Perturbation");
  await expect(page.getByTestId("test-stats")).toContainText("Iterations: 2 of 100");
  // The first sample draws Aggression's line from Iteration 0.
  await expect.poll(() => pixelsOf(page, "spsa-chart", FIRST_PARAMETER)).toBeGreaterThan(0);
  // Dev won every pair, so each parameter moved its sign's way: Δ is no longer 0.
  await expect(table.getByRole("row", { name: /Scale/ }).getByRole("cell").nth(3)).not.toHaveText(
    "0",
  );
  const oneSample = await spsaImage(page);
  expect((await reportOf([first, second])).ok()).toBe(true);
  await expect(page.getByTestId("test-stats")).toContainText("Iterations: 4 of 100");
  await expect.poll(() => spsaImage(page)).not.toBe(oneSample);
  await expect(page.locator("body")).toHaveAttribute("data-loaded-once", "yes");

  // Clicking a legend entry shows that parameter alone; clicking it again, all of them.
  const legend = page.getByTestId("spsa-chart").locator(".u-legend .u-series");
  await legend.filter({ hasText: "Scale" }).click();
  await expect(legend.filter({ hasText: "Aggression" })).toHaveClass(/u-off/);
  await expect.poll(() => pixelsOf(page, "spsa-chart", FIRST_PARAMETER)).toBe(0);
  await legend.filter({ hasText: "Scale" }).click();
  await expect(legend.filter({ hasText: "Aggression" })).not.toHaveClass(/u-off/);
  await expect.poll(() => pixelsOf(page, "spsa-chart", FIRST_PARAMETER)).toBeGreaterThan(0);
  await worker.dispose();
});
