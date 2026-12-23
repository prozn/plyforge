import { expect, test } from "@playwright/test";
import { signIn } from "./admin";
import { CSRF, createTest } from "./fixtures";
import {
  type Batch,
  batchOf,
  bench,
  fakeWorker,
  perturbationsReport,
  SPSA_PARAMETERS,
} from "./worker";

const LANES = 4;

test("the workers pages show the Batch on each of a worker's Lanes", async ({ page }, testInfo) => {
  await signIn(page);
  const testId = await createTest(page, {
    type: "spsa",
    overrides: { tc: "10+0.1", pairs_per_perturbation: 2, parameters: SPSA_PARAMETERS },
  });
  const worker = await fakeWorker(page, { name: "e2e-lanes", threads: LANES });
  // Before the tests other specs left, so every Lane gets a Batch of this one.
  const raised = await page.request.patch(`/api/v1/tests/${testId}`, {
    headers: CSRF,
    data: { priority: 1 },
  });
  await expect(raised).toBeOK();
  try {
    const batches: Batch[] = [];
    while (batches.length < LANES) {
      const threads = LANES - batches.length;
      const batch = await batchOf(worker, testId, { threads, playing: batches });
      await bench(worker, batch);
      batches.push(batch);
    }
    const [first] = batches;
    if (!first?.perturbation) throw new Error("the first Batch has no Perturbation");
    const report = await worker.post(`/worker/batch/${first.id}/report`, {
      data: perturbationsReport([first.perturbation]),
    });
    await expect(report).toBeOK();

    await page.goto("/workers");
    const row = page.getByTestId("worker-row").filter({ hasText: "e2e-lanes" });
    await expect(row).toContainText(`#${testId}`);
    await expect(row).toContainText(`${LANES} batches`);
    await testInfo.attach("workers", { path: await shot("workers") });

    await row.getByRole("link", { name: "e2e-lanes" }).click();
    const live = page.getByTestId("worker-live-batches").locator("tbody tr");
    await expect(live).toHaveCount(LANES);
    await expect(live.first()).toContainText(String(first.id));
    await expect(live.first()).toContainText("1 slot · 1 thread");
    await expect(live.first()).toContainText("+4 −0 =0");
    await expect(live.first()).toContainText("5 min left");
    await testInfo.attach("worker", { path: await shot("worker") });
  } finally {
    // Left open, it would come before the tests of later specs.
    await page.request.post(`/api/v1/tests/${testId}/cancel`, { headers: CSRF });
    await worker.dispose();
  }

  async function shot(name: string): Promise<string> {
    const path = testInfo.outputPath(`${name}.png`);
    await page.screenshot({ path, fullPage: true });
    return path;
  }
});
