import { type APIRequestContext, expect, request, test } from "@playwright/test";
import { signIn } from "./admin";

const CSRF = { "X-Plyforge-CSRF": "1" };

type Batch = { id: number; test_id: number; pair_start: number };

/** A worker that speaks the protocol by hand, so the test decides when it reports. */
async function fakeWorker(baseURL: string, token: string): Promise<APIRequestContext> {
  const worker = await request.newContext({
    baseURL,
    extraHTTPHeaders: {
      Authorization: `Bearer ${token}`,
      "X-Plyforge-Worker-Id": crypto.randomUUID(),
      "X-Plyforge-Protocol-Version": "2",
    },
  });
  const hello = await worker.post("/worker/hello", {
    data: {
      name: "e2e-fake",
      version: "0.0.0",
      capabilities: { os: "linux", arch: "x86_64", threads: 1 },
    },
  });
  expect(hello.ok()).toBe(true);
  return worker;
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

test("the test page updates live as a worker reports", async ({ page, baseURL }) => {
  const repoUrl = process.env.PLYFORGE_E2E_REPO_URL;
  if (!repoUrl || !baseURL) throw new Error("PLYFORGE_E2E_REPO_URL is not set; run `just e2e`");
  await signIn(page);
  const api = page.request;
  const engines = await (await api.get("/api/v1/engines")).json();
  if (!engines.items.some((e: { slug: string }) => e.slug === "stub")) {
    const created = await api.post("/api/v1/engines", {
      headers: CSRF,
      data: { name: "Stub", repo_url: repoUrl, build_dir: "src" },
    });
    expect(created.ok()).toBe(true);
  }
  const created = await api.post("/api/v1/tests", {
    headers: CSRF,
    data: { engine: "stub", dev_ref: "main", base_ref: "main", tc: "10+0.1", games: 100 },
  });
  expect(created.ok()).toBe(true);
  const token = await api.post("/api/v1/worker-tokens", { headers: CSRF, data: { label: "e2e" } });
  const worker = await fakeWorker(baseURL, (await token.json()).token);

  // The oldest test with free pairs gets the Batch; follow whichever one that is.
  const batch: Batch = (await (await worker.post("/worker/batch")).json()).batch;
  await page.goto(`/tests/${batch.test_id}`);
  await expect(page.getByTestId("test-state")).toHaveText("Running");
  await expect(page.getByTestId("elo-chart")).toHaveAttribute("data-points", "0");
  // Lost on a reload, so it shows the page updated in place.
  await page.evaluate(() => document.body.setAttribute("data-loaded-once", "yes"));

  expect(
    (await worker.post(`/worker/batch/${batch.id}/report`, { data: report(batch, 2) })).ok(),
  ).toBe(true);
  await expect(page.getByTestId("test-stats")).toContainText("Pairs: 2");
  await expect(page.getByTestId("test-stats")).toContainText("Ptnml(0-2): [0, 0, 0, 2, 0]");
  await expect(page.getByTestId("elo-chart")).toHaveAttribute("data-points", "1");

  expect(
    (await worker.post(`/worker/batch/${batch.id}/report`, { data: report(batch, 5) })).ok(),
  ).toBe(true);
  await expect(page.getByTestId("test-stats")).toContainText("Pairs: 5");
  await expect(page.getByTestId("elo-chart")).toHaveAttribute("data-points", "2");
  await expect(page.locator("body")).toHaveAttribute("data-loaded-once", "yes");
  await worker.dispose();
});

test("on a phone the pentanomial chart sits below the stats", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signIn(page);
  await page
    .getByRole("link", { name: /^#\d+$/ })
    .first()
    .click();

  const stats = await page.getByTestId("test-stats").boundingBox();
  const chart = await page.getByTestId("pentanomial-chart").boundingBox();
  expect(stats).not.toBeNull();
  expect(chart).not.toBeNull();
  if (stats && chart) {
    expect(chart.y).toBeGreaterThanOrEqual(stats.y + stats.height);
    expect(chart.width).toBeGreaterThan(300);
  }
});
