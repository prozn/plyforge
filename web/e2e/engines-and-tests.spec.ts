import { expect, test } from "@playwright/test";
import { signIn } from "./admin";

test("a member registers an Engine and creates a Fixed-games test", async ({ page }) => {
  const repoUrl = process.env.PLYFORGE_E2E_REPO_URL;
  if (!repoUrl) throw new Error("PLYFORGE_E2E_REPO_URL is not set; run `just e2e`");
  await signIn(page);

  await page.getByRole("link", { name: "Engines" }).click();
  await page.getByLabel("Name").fill("Stub");
  await page.getByLabel("Repository URL").fill(repoUrl);
  await page.getByLabel("Build directory").fill("src");
  await page.getByRole("button", { name: "Register Engine" }).click();
  await expect(page.getByRole("cell", { name: "Stub", exact: true })).toBeVisible();

  await page.getByRole("link", { name: "Tests" }).click();
  await page.getByRole("link", { name: "New test" }).click();
  await expect(page.getByLabel("Engine")).toHaveValue("stub");
  await expect(page.getByLabel("Base Revision")).toHaveValue("main");
  await page.getByLabel("Dev Revision").fill("main");
  await page.getByLabel("Games").fill("100");
  await page.getByRole("button", { name: "Create test" }).click();

  await expect(page).toHaveURL(/\/tests\/\d+$/);
  await expect(page.getByTestId("test-state")).toHaveText("Pending");
  await expect(page.getByTestId("dev-revision")).toHaveText(/^main \([0-9a-f]{8}\)$/);
  await expect(page.getByTestId("test-stats")).toContainText("Games: 0 of 100");

  await page.getByRole("link", { name: "Tests" }).click();
  await expect(page.getByRole("link", { name: /^#\d+$/ })).toBeVisible();
});
