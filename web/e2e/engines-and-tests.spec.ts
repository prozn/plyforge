import { expect, test } from "@playwright/test";
import { signIn } from "./admin";
import { CSRF } from "./fixtures";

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

test("creating and cloning an SPSA test uses one shared engine configuration", async ({ page }) => {
  const repoUrl = process.env.PLYFORGE_E2E_REPO_URL;
  if (!repoUrl) throw new Error("PLYFORGE_E2E_REPO_URL is not set; run `just e2e`");
  await signIn(page);
  const engines = await (await page.request.get("/api/v1/engines")).json();
  if (!engines.items.some((e: { slug: string }) => e.slug === "stub")) {
    const engine = await page.request.post("/api/v1/engines", {
      headers: CSRF,
      data: { name: "Stub", repo_url: repoUrl, build_dir: "src" },
    });
    expect(engine.ok()).toBe(true);
  }

  await page.goto("/tests/new");
  await page.getByRole("button", { name: "SPSA", exact: true }).click();
  await expect(page.getByLabel("Engine", { exact: true })).toHaveValue("stub");
  await expect(page.getByLabel("Revision", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Bench", { exact: true })).toBeVisible();
  for (const setting of ["profile", "network", "threads", "hash", "options"]) {
    await expect(page.getByTestId(`setting-${setting}`)).toBeVisible();
  }
  await expect(page.getByLabel("Dev Engine")).toHaveCount(0);
  await expect(page.getByLabel("Base Engine")).toHaveCount(0);
  await expect(page.getByLabel("Dev Revision")).toHaveCount(0);
  await expect(page.getByLabel("Base Revision")).toHaveCount(0);
  await expect(page.getByTestId("setting-dev.threads")).toHaveCount(0);
  await expect(page.getByTestId("setting-base.threads")).toHaveCount(0);

  // SPRT and Fixed-games still offer separate Dev and Base configurations.
  await page.getByRole("button", { name: "SPRT", exact: true }).click();
  await expect(page.getByLabel("Dev Engine")).toBeVisible();
  await expect(page.getByLabel("Base Engine")).toBeVisible();
  await expect(page.getByLabel("Dev Revision")).toBeVisible();
  await expect(page.getByLabel("Base Revision")).toBeVisible();
  await expect(page.getByTestId("setting-dev.threads")).toBeVisible();
  await expect(page.getByTestId("setting-base.threads")).toBeVisible();

  await page.getByRole("button", { name: "SPSA", exact: true }).click();
  await page.getByLabel("Revision", { exact: true }).fill("main");
  await page
    .getByTestId("setting-parameters")
    .getByRole("button", { name: /^Parameters:/ })
    .click();
  await page
    .getByLabel("Parameters", { exact: true })
    .fill("Futility, int, 100, 0, 200, 10, 0.002");
  await page.getByLabel("Parameters", { exact: true }).press("Control+Enter");
  await page
    .getByTestId("setting-threads")
    .getByRole("button", { name: /^Threads:/ })
    .click();
  await page.getByLabel("Threads", { exact: true }).fill("2");
  await page.getByLabel("Threads", { exact: true }).press("Enter");
  await page
    .getByTestId("setting-options")
    .getByRole("button", { name: /^Extra UCI options:/ })
    .click();
  await page.getByLabel("Extra UCI options", { exact: true }).fill("Contempt=5");
  await page.getByLabel("Extra UCI options", { exact: true }).press("Enter");
  await page.getByRole("button", { name: "Create test" }).click();

  await expect(page).toHaveURL(/\/tests\/\d+$/);
  const spsaPath = new URL(page.url()).pathname;
  await expect(page.getByTestId("dev-revision")).toHaveText(/^main \([0-9a-f]{8}\)$/);
  await expect(page.getByTestId("base-revision")).toHaveCount(0);
  const created = await (await page.request.get(`/api/v1${spsaPath}`)).json();
  expect(created.type).toBe("spsa");
  expect(created.dev).toEqual(created.base);
  expect(created.dev_threads).toBe(2);
  expect(created.base_threads).toBe(2);
  expect(created.dev_options).toBe("Contempt=5");
  expect(created.base_options).toBe("Contempt=5");

  await page.getByRole("link", { name: "Clone", exact: true }).click();
  await expect(page.getByTestId("clone-note")).toContainText(
    "with its Revision, Preset and Overrides",
  );
  await expect(page.getByLabel("Engine", { exact: true })).toHaveValue("stub");
  await expect(page.getByLabel("Revision", { exact: true })).toHaveValue("main");
  await expect(page.getByLabel("Base Engine")).toHaveCount(0);
  await expect(page.getByTestId("setting-threads")).toContainText("2");
  await expect(page.getByTestId("setting-options")).toContainText("Contempt=5");
  await expect(page.getByTestId("setting-parameters")).toContainText("Futility");
  await page.getByRole("button", { name: "Create test" }).click();

  await expect(page).toHaveURL(/\/tests\/\d+$/);
  const clonePath = new URL(page.url()).pathname;
  expect(clonePath).not.toBe(spsaPath);
  const clonedTest = await (await page.request.get(`/api/v1${clonePath}`)).json();
  expect(clonedTest.dev).toEqual(clonedTest.base);
  expect(clonedTest.dev_threads).toBe(2);
  expect(clonedTest.dev_options).toBe("Contempt=5");

  await expect(await page.request.delete(`/api/v1${clonePath}`, { headers: CSRF })).toBeOK();
  await expect(await page.request.delete(`/api/v1${spsaPath}`, { headers: CSRF })).toBeOK();
});
