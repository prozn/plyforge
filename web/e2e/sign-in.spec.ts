import { expect, test } from "@playwright/test";
import { admin } from "./admin";

const { username, password } = admin;

test("the first admin is created from the setup link and signs in", async ({ page }) => {
  const setupLink = process.env.PLYFORGE_E2E_SETUP_LINK;
  if (!setupLink) throw new Error("PLYFORGE_E2E_SETUP_LINK is not set; run `just e2e`");

  await page.goto(setupLink);
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Create admin account" }).click();
  await expect(page.getByTestId("signed-in-as")).toHaveText(username);

  // The username menu holds the personal actions, Sign out last.
  await page.getByTestId("signed-in-as").click();
  await expect(page.getByTestId("user-menu").locator("a, button")).toHaveText([
    "Account",
    "Worker tokens",
    "API tokens",
    "Sign out",
  ]);
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();

  await page.goto("/");
  await expect(page).toHaveURL(/\/sign-in/);
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(page.getByTestId("signed-in-as")).toHaveText(username);
  await expect(page.getByRole("heading", { name: "No tests yet" })).toBeVisible();
});
