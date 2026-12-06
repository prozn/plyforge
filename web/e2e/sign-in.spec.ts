import { expect, type Page, test } from "@playwright/test";
import { admin } from "./admin";

const { username, password } = admin;

async function signInAs(page: Page) {
  await page.goto("/sign-in");
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("signed-in-as")).toHaveText(username);
}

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

test("an admin finds every Settings section, and Settings opens Engines", async ({ page }) => {
  await signInAs(page);
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link")).toHaveText([
    "Tests",
    "Workers",
    "Settings",
  ]);

  await page.getByRole("link", { name: "Settings", exact: true }).click();
  await expect(page).toHaveURL(/\/settings\/engines$/);
  await expect(page.getByRole("heading", { name: "Engines", level: 1 })).toBeVisible();
  const sections = page.getByRole("navigation", { name: "Settings" }).getByRole("link");
  await expect(sections).toHaveText([
    "Engines",
    "Books",
    "Test defaults",
    "Storage",
    "Users",
    "Audit log",
  ]);
  await expect(page.getByRole("link", { name: "Books", exact: true })).toHaveCount(1);

  for (const name of ["Books", "Test defaults", "Storage", "Users", "Audit log"]) {
    await sections.getByText(name, { exact: true }).click();
    await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
    await expect(sections.getByText(name, { exact: true })).toHaveAttribute("aria-current", "page");
  }
  await sections.getByText("Storage", { exact: true }).click();
  await expect(page.getByRole("heading", { name: "PGN retention" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Disk usage" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Upload limits" })).toBeVisible();
});

test("Worker tokens are listed and created from the username menu", async ({ page }) => {
  await signInAs(page);
  await page.getByRole("link", { name: "Workers", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Workers", level: 1 })).toBeVisible();
  await expect(page.getByRole("link", { name: "Worker tokens" })).toHaveCount(0);
  await page.getByRole("button", { name: "Connect a worker" }).click();
  await page.getByRole("link", { name: "Worker tokens" }).click();
  await expect(page.getByRole("heading", { name: "Worker tokens", level: 1 })).toBeVisible();

  await page.goto("/");
  await page.getByTestId("signed-in-as").click();
  await page.getByTestId("user-menu").getByRole("link", { name: "Worker tokens" }).click();
  await expect(page.getByTestId("user-menu")).toBeHidden();
  await page.getByLabel("Label").fill("laptop");
  await page.getByRole("button", { name: "Create token" }).click();
  await expect(page.getByRole("status")).toContainText("plfw_");
  await expect(page.getByRole("cell", { name: "laptop", exact: true })).toBeVisible();
});

test("signing out everywhere ends every browser's session after a confirmation", async ({
  page,
  browser,
}) => {
  await signInAs(page);
  const other = await browser.newContext();
  const elsewhere = await other.newPage();
  await signInAs(elsewhere);

  await page.getByTestId("signed-in-as").click();
  await page.getByTestId("user-menu").getByRole("link", { name: "Account" }).click();
  const sessions = page.getByRole("region", { name: "Sessions" });

  // Dismissing the confirmation keeps every session.
  page.once("dialog", (dialog) => {
    expect(dialog.message()).toContain("including this one");
    void dialog.dismiss();
  });
  await sessions.getByRole("button", { name: "Sign out everywhere" }).click();
  await expect(page.getByTestId("signed-in-as")).toHaveText(username);

  page.once("dialog", (dialog) => void dialog.accept());
  await sessions.getByRole("button", { name: "Sign out everywhere" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();

  await elsewhere.goto("/");
  await expect(elsewhere).toHaveURL(/\/sign-in/);
  await other.close();

  // Sign out in Sessions ends only this browser's session.
  await signInAs(page);
  await page.goto("/account");
  await page
    .getByRole("region", { name: "Sessions" })
    .getByRole("button", { name: "Sign out", exact: true })
    .click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});
