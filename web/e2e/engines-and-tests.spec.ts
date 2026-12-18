import { expect, test } from "@playwright/test";
import { signIn } from "./admin";
import { CSRF, createTest, registerStub } from "./fixtures";

test("a member registers an Engine and creates a Fixed-games test", async ({ page }) => {
  const repoUrl = process.env.PLYFORGE_E2E_REPO_URL;
  if (!repoUrl) throw new Error("PLYFORGE_E2E_REPO_URL is not set; run `just e2e`");
  await signIn(page);

  await page.getByRole("link", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Register Engine" }).click();
  await page.getByLabel("Name").fill("Stub");
  await page.getByLabel("Repository URL").fill(repoUrl);
  await page.getByLabel("Build directory").fill("src");
  await page.getByRole("button", { name: "Register Engine" }).click();

  // Registering opens the Engine's page, with its default Build profile.
  await expect(page).toHaveURL(/\/settings\/engines\/stub$/);
  await expect(page.getByRole("heading", { name: "Stub", level: 1 })).toBeVisible();
  await expect(
    page.getByRole("navigation", { name: "Settings" }).getByRole("link", { name: "Engines" }),
  ).toHaveAttribute("aria-current", "page");
  await page.getByRole("link", { name: "Build profiles & Networks" }).click();
  await expect(page).toHaveURL(/\/settings\/engines\/stub\?tab=builds$/);
  await expect(page.getByRole("cell", { name: "cd src && make" })).toBeVisible();
  await page.getByRole("link", { name: "← Engines" }).click();
  await expect(page.getByRole("link", { name: "Stub", exact: true })).toBeVisible();

  await page.getByRole("link", { name: "Tests" }).click();
  await page.getByRole("link", { name: "New test" }).click();
  await expect(page.getByLabel("Dev Engine")).toHaveValue("stub");
  await expect(page.getByLabel("Base Revision")).toHaveAttribute("placeholder", "main");
  await page.getByLabel("Dev Revision").fill("main");
  // Settings come from the defaults; changing one makes it an Override.
  const games = page.getByTestId("setting-games");
  await expect(games.getByTestId("source-tag")).toHaveText("Instance");
  await games.getByRole("button", { name: /^Games: 1,?000/ }).click();
  await page.getByLabel("Games", { exact: true }).fill("100");
  await page.getByLabel("Games", { exact: true }).press("Enter");
  await expect(page.getByText("Changed from defaults (1)")).toBeVisible();
  await expect(games.getByTestId("source-tag")).toHaveText("Override");
  await page.getByRole("button", { name: "Create test" }).click();

  await expect(page).toHaveURL(/\/tests\/\d+$/);
  await expect(page.getByTestId("test-state")).toHaveText("Queued");
  await expect(page.getByTestId("dev-revision")).toHaveText(/^main \([0-9a-f]{8}\)$/);
  await expect(page.getByTestId("test-stats")).toContainText("Games: 0 of 100");

  await page.getByRole("link", { name: "Tests" }).click();
  await expect(page.getByRole("link", { name: /^#\d+$/ })).toBeVisible();

  // The test page header controls the test.
  await page.getByRole("link", { name: /^#\d+$/ }).click();
  await expect(page).toHaveURL(/\/tests\/\d+$/);
  const testId = new URL(page.url()).pathname.split("/").at(-1);
  const actions = page.getByTestId("test-actions");
  await actions.getByRole("button", { name: "Pause" }).click();
  await expect(page.getByTestId("test-state")).toHaveText("Paused");

  await actions.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("Throughput").fill("250");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByTestId("throughput")).toHaveText("250");

  await actions.getByRole("button", { name: "Resume" }).click();
  await expect(page.getByTestId("test-state")).toHaveText("Queued");

  // History is collapsed until opened, and lists what was done to the test.
  const history = page.getByTestId("test-history");
  await history.getByText("History").click();
  await expect(history.getByTestId("audit-entry")).toHaveText([
    /Test resumed/,
    /Test edited.*Throughput 100 → 250/,
    /Test paused/,
    /Test created/,
  ]);

  // A clone uses instance throughput even when its Engine supplies another default.
  const defaults = "/api/v1/engines/stub/defaults/fixed_games";
  await expect(
    await page.request.put(defaults, { headers: CSRF, data: { throughput: 175 } }),
  ).toBeOK();
  await page.getByRole("link", { name: "Clone", exact: true }).click();
  await expect(page.getByTestId("clone-note")).toBeVisible();
  const throughput = page.getByTestId("setting-throughput");
  await expect(throughput.getByTestId("source-tag")).toHaveText("Instance");
  await expect(throughput.getByRole("button", { name: /^Throughput: 100/ })).toBeVisible();
  await page.getByRole("button", { name: "Create test" }).click();
  await expect(page).toHaveURL(/\/tests\/\d+$/);
  await expect(page.getByTestId("throughput")).toHaveText("100");
  const clonePath = new URL(page.url()).pathname;
  await expect(await page.request.delete(`/api/v1${clonePath}`, { headers: CSRF })).toBeOK();
  await expect(await page.request.put(defaults, { headers: CSRF, data: {} })).toBeOK();
  await page.goto(`/tests/${testId}`);

  page.once("dialog", (dialog) => dialog.accept());
  await actions.getByRole("button", { name: "Delete" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("link", { name: `#${testId}`, exact: true })).toHaveCount(0);

  // The audit log keeps the deletion, with what the test was.
  await page.getByRole("link", { name: "Settings", exact: true }).click();
  await page.getByRole("link", { name: "Audit log" }).click();
  await page.getByLabel("What").selectOption("test.deleted");
  await expect(page.getByTestId("audit-entry").first()).toContainText(`#${testId}, queued`);
});

test("an SPSA test has one Tuned configuration, which its clone keeps", async ({ page }) => {
  await signIn(page);
  await registerStub(page);

  // Without Parameters, which no default gives, the other defaults still show.
  await page.goto("/tests/new");
  await page.getByRole("button", { name: "SPSA", exact: true }).click();
  await expect(page.getByTestId("setting-parameters")).toContainText(
    "No default gives the Parameters.",
  );
  for (const path of ["iterations", "spsa_alpha", "spsa_gamma", "a_ratio"]) {
    const row = page.getByTestId(`setting-${path}`);
    await expect(row.getByTestId("source-tag")).toHaveText("Instance");
  }

  const defaults = "/api/v1/engines/stub/defaults/spsa";
  const parameter = { name: "Aggression", kind: "int", start: 100, min: 0, max: 200 };
  await expect(
    await page.request.put(defaults, {
      headers: CSRF,
      data: { parameters: [{ ...parameter, c_end: 10, r_end: 0.002 }] },
    }),
  ).toBeOK();

  await page.goto("/tests/new");
  await page.getByRole("button", { name: "SPSA", exact: true }).click();
  // One Engine, Revision and Bench, and one of each per-side setting.
  await expect(page.getByLabel("Engine", { exact: true })).toHaveValue("stub");
  await expect(page.getByLabel("Dev Engine")).toHaveCount(0);
  await expect(page.getByLabel("Base Revision")).toHaveCount(0);
  await expect(page.getByLabel("Bench", { exact: true })).toBeVisible();
  await expect(page.getByTestId("setting-base.hash")).toHaveCount(0);
  await page.getByLabel("Revision", { exact: true }).fill("main");
  const hash = page.getByTestId("setting-dev.hash");
  await hash.getByRole("button", { name: /^Hash: .*Change$/ }).click();
  await page.getByLabel("Hash", { exact: true }).fill("32");
  await page.getByLabel("Hash", { exact: true }).press("Enter");
  await expect(hash.getByTestId("source-tag")).toHaveText("Override");
  await page.getByRole("button", { name: "Create test" }).click();

  // Both sides play the one configuration.
  await expect(page).toHaveURL(/\/tests\/\d+$/);
  const created = new URL(page.url()).pathname;
  const revision = /^main \([0-9a-f]{8}\)$/;
  await expect(page.getByTestId("dev-revision")).toHaveText(revision);
  // The page shows the one Tuned configuration, with no Base beside it.
  await expect(page.getByTestId("side-settings")).toContainText("Tuned configuration");
  await expect(page.getByTestId("base-revision")).toHaveCount(0);
  const test = await (await page.request.get(`/api/v1${created}`)).json();
  expect([test.dev_hash, test.base_hash]).toEqual([32, 32]);

  // Its clone opens the one-configuration form, with its Revision and Override.
  await page.getByRole("link", { name: "Clone", exact: true }).click();
  await expect(page.getByTestId("clone-note")).toBeVisible();
  await expect(page.getByRole("button", { name: "SPSA", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.getByLabel("Revision", { exact: true })).toHaveValue("main");
  await expect(page.getByLabel("Base Revision")).toHaveCount(0);
  await expect(hash.getByTestId("source-tag")).toHaveText("Override");
  await expect(page.getByTestId("clone-changed")).toHaveCount(0);
  await page.getByRole("button", { name: "Create test" }).click();
  await expect(page).toHaveURL(/\/tests\/\d+$/);
  const cloned = new URL(page.url()).pathname;
  expect(cloned).not.toBe(created);
  const again = await (await page.request.get(`/api/v1${cloned}`)).json();
  expect([again.dev_hash, again.base_hash]).toEqual([32, 32]);

  for (const path of [created, cloned]) {
    await expect(await page.request.delete(`/api/v1${path}`, { headers: CSRF })).toBeOK();
  }
  await expect(await page.request.put(defaults, { headers: CSRF, data: {} })).toBeOK();
});

test("a test's row menu opens over the page, not cut off by its table", async ({ page }) => {
  await signIn(page);
  await createTest(page);
  await page.goto("/");
  // The last row's menu reaches past the bottom of the table.
  const row = page.getByRole("region", { name: "Queued" }).locator("tbody tr").last();
  await row.hover();
  const button = row.getByRole("button", { name: /^Actions for test #/ });
  await button.click();
  const menu = page.locator(`#${await button.getAttribute("aria-controls")}`);
  await expect(menu).toBeVisible();
  // Every item is on top where it is drawn, so none is clipped or covered.
  const covered = await menu.evaluate(
    (box) =>
      [...box.children].filter((item) => {
        const { left, top, width, height } = item.getBoundingClientRect();
        const hit = document.elementFromPoint(left + width / 2, top + height / 2);
        return !hit || !item.contains(hit);
      }).length,
  );
  expect(covered).toBe(0);
  await menu.getByRole("link", { name: "Open" }).click();
  await expect(page).toHaveURL(/\/tests\/\d+$/);
});
