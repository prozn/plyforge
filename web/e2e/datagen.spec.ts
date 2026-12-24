import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";
import { signIn } from "./admin";
import { CSRF, expectToFitTheScreen } from "./fixtures";
import { benchDatagen, datagenBatchOf, fakeWorker } from "./worker";

// Training data recorded from a real engine: three games of 484 positions, as the README
// beside it says.
const CHUNK = fileURLToPath(
  new URL("../../server/tests/data/viriformat/mudskipper-3-games.vf", import.meta.url),
);

test("a Datagen run is created, played to its target and downloaded", async ({ page, browser }) => {
  const chunk = await readFile(CHUNK);
  await signIn(page);
  // An Engine of its own, so that no other spec finds the stub already registered.
  const engine = await page.request.post("/api/v1/engines", {
    headers: CSRF,
    data: { name: "Training", repo_url: process.env.PLYFORGE_E2E_REPO_URL, build_dir: "src" },
  });
  await expect(engine).toBeOK();

  // The Engine takes Datagen runs once it has a datagen command.
  await page.goto("/settings/engines/training?tab=defaults");
  const datagen = page.locator("section", { has: page.getByRole("heading", { name: "Datagen" }) });
  await datagen.getByRole("button", { name: "Edit" }).click();
  await datagen.getByLabel("Command").fill("{exe} datagen {games} {out} --seed {seed} {extra}");
  await datagen.getByRole("button", { name: "Save" }).click();
  await expect(datagen.getByText("--seed {seed}")).toBeVisible();

  await page.getByRole("link", { name: "Datagen", exact: true }).click();
  await page.getByRole("link", { name: "New Datagen run" }).click();
  await page.getByLabel("Engine").selectOption("training");
  await page.getByLabel("Revision").fill("main");
  await page.getByLabel("Target positions").fill("0.968k");
  await page.getByLabel("Games per Chunk").fill("3");
  await page.getByRole("button", { name: "Create Datagen run" }).click();
  await expect(page).toHaveURL(/\/datagen\/\d+$/);
  const state = page.getByTestId("test-state");
  await expect(state).toHaveText("Queued");
  const runId = Number(page.url().split("/").at(-1));

  // Its author holds it, edits it and lets it go on.
  const actions = page.getByTestId("datagen-actions");
  await actions.getByRole("button", { name: "Pause" }).click();
  await expect(state).toHaveText("Paused");
  await actions.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("Extra arguments").fill("--soft-nodes 5000");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("--soft-nodes 5000", { exact: true })).toBeVisible();
  await actions.getByRole("button", { name: "Resume" }).click();
  await expect(state).toHaveText("Queued");

  const worker = await fakeWorker(page, { name: "e2e-datagen" });
  const visitorContext = await browser.newContext();
  try {
    const batch = await datagenBatchOf(worker, runId);
    await benchDatagen(worker, batch);
    await expect(state).toHaveText("Running");

    // The page follows each Chunk without a reload.
    const upload = async (index: number) => {
      const reply = await worker.put(`/worker/batch/${batch.id}/chunks/${index}`, { data: chunk });
      await expect(reply).toBeOK();
    };
    await upload(0);
    await expect(page.getByTestId("datagen-positions")).toContainText("50.0% of 968");
    await expect(page.getByTestId("datagen-positions-per-game")).toContainText("161.3");
    await upload(1);
    await expect(state).toHaveText("Finished");
    await expect(page.getByTestId("datagen-positions")).toContainText("100% of 968");

    // It has ended, so only its Training data is left to delete, and its History says how it
    // went.
    await expect(actions.getByRole("button")).toHaveText(["Delete Training data"]);
    const history = page.getByTestId("datagen-history");
    await history.getByRole("heading", { name: "History" }).click();
    await expect(history.getByTestId("audit-entry")).toContainText([
      "At its target, with 968 positions",
      "Datagen run resumed",
      "Extra arguments none → --soft-nodes 5000",
      "Datagen run paused",
      "Datagen run created",
    ]);

    const downloading = page.waitForEvent("download");
    await page.getByTestId("download-training-data").click();
    const download = await downloading;
    expect(download.suggestedFilename()).toBe(`plyforge-datagen-run-${runId}.vf`);
    expect(await readFile(await download.path())).toEqual(Buffer.concat([chunk, chunk]));

    // On a phone, the run, the list and the form all fit the screen.
    const desktop = page.viewportSize();
    await page.setViewportSize({ width: 390, height: 844 });
    await expectToFitTheScreen(page);
    await page.goto("/datagen");
    await expect(page.getByTestId("datagen-runs")).toBeVisible();
    await expectToFitTheScreen(page);
    await page.getByRole("link", { name: "New Datagen run" }).click();
    await expect(page.getByLabel("Target positions")).toBeVisible();
    await expectToFitTheScreen(page);
    if (desktop) await page.setViewportSize(desktop);

    // Visitors to the Public view find the run too, without its download.
    await page.request.patch("/api/v1/instance/settings", {
      headers: CSRF,
      data: { public_view: true },
    });
    const visitor = await visitorContext.newPage();
    await visitor.goto("/datagen");
    await expect(visitor.getByRole("link", { name: "New Datagen run" })).toHaveCount(0);
    await visitor.getByRole("link", { name: `#${runId}`, exact: true }).click();
    await expect(visitor.getByTestId("datagen-positions")).toContainText("968");
    await expect(visitor.getByTestId("download-training-data")).toHaveCount(0);
    await expect(visitor.getByTestId("datagen-history")).toHaveCount(0);

    // Its author gives up the data but keeps the run.
    await page.goto(`/datagen/${runId}`);
    page.once("dialog", (dialog) => dialog.accept());
    await actions.getByRole("button", { name: "Delete Training data" }).click();
    await expect(page.getByTestId("datagen-data-size")).toContainText("Deleted");
    await expect(page.getByTestId("download-training-data")).toHaveCount(0);
    await expect(page.getByTestId("datagen-positions")).toContainText("968");
  } finally {
    await visitorContext.close();
    await worker.dispose();
    // Out of the test form, whose first Engine other specs expect to be the stub.
    await page.request.post("/api/v1/engines/training/archive", { headers: CSRF });
    await page.request.patch("/api/v1/instance/settings", {
      headers: CSRF,
      data: { public_view: false },
    });
  }
});
