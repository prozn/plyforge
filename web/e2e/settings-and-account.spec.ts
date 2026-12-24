import { expect, test } from "@playwright/test";
import { admin, signIn, submitSignIn } from "./admin";
import { CSRF } from "./fixtures";

const { username } = admin;

test("an admin finds every Settings section, and Settings opens Engines", async ({ page }) => {
  await signIn(page);
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link")).toHaveText([
    "Tests",
    "Datagen",
    "Workers",
    "Leaderboard",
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
    "Access",
    "Webhooks",
    "Audit log",
  ]);
  await expect(page.getByRole("link", { name: "Books", exact: true })).toHaveCount(1);

  for (const name of [
    "Books",
    "Test defaults",
    "Storage",
    "Users",
    "Access",
    "Webhooks",
    "Audit log",
  ]) {
    await sections.getByText(name, { exact: true }).click();
    await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
    await expect(sections.getByText(name, { exact: true })).toHaveAttribute("aria-current", "page");
  }
  await sections.getByText("Storage", { exact: true }).click();
  await expect(page.getByRole("heading", { name: "PGN retention" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Training data retention" })).toBeVisible();
  // Set from the free space at the first start.
  await expect(page.getByLabel("Pause Datagen runs at")).toHaveValue(/^[1-9]\d*$/);
  await expect(page.getByRole("heading", { name: "Free disk space" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Upload limits" })).toBeVisible();
});

test("Worker tokens are listed and created from the username menu", async ({ page }) => {
  await signIn(page);
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Workers" })
    .click();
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
  await signIn(page);
  const other = await browser.newContext();
  const elsewhere = await other.newPage();
  await signIn(elsewhere);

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
  await signIn(page);
  const kept = await browser.newContext();
  const stillSignedIn = await kept.newPage();
  await signIn(stillSignedIn);
  await page.goto("/account");
  await page
    .getByRole("region", { name: "Sessions" })
    .getByRole("button", { name: "Sign out", exact: true })
    .click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await stillSignedIn.reload();
  await expect(stillSignedIn.getByTestId("signed-in-as")).toHaveText(username);
  await kept.close();
});

test("a member changes their password from Account, signing out other browsers", async ({
  page,
  browser,
}) => {
  await signIn(page);
  const invite = await page.request.post("/api/v1/invites", {
    headers: CSRF,
    data: { role: "member" },
  });
  const token = new URL((await invite.json()).link).searchParams.get("invite");
  const member = await browser.newContext();
  const joined = await member.request.post("/auth/register", {
    headers: CSRF,
    data: { username: "linus", password: "linus-old-password", invite: token },
  });
  expect(joined.ok()).toBe(true);
  const other = await browser.newContext();
  const elsewhere = await other.newPage();
  await signIn(elsewhere, { username: "linus", password: "linus-old-password" });

  const own = await member.newPage();
  await own.goto("/account");
  await own.getByRole("button", { name: "Change password" }).click();
  const form = own.getByRole("form", { name: "Change password" });

  // A wrong current password and a mismatched confirmation are both reported.
  await form.getByLabel("Current password").fill("not-the-password");
  await form.getByLabel("New password", { exact: true }).fill("linus-new-password");
  await form.getByLabel("Confirm new password").fill("linus-new-password");
  await form.getByRole("button", { name: "Change password" }).click();
  await expect(form.getByRole("alert")).toHaveText("Your current password is wrong.");
  await form.getByLabel("Current password").fill("linus-old-password");
  await form.getByLabel("Confirm new password").fill("something-else");
  await form.getByRole("button", { name: "Change password" }).click();
  await expect(form.getByRole("alert")).toHaveText("The passwords don't match.");

  // Four emoji pass the browser's length check, which counts UTF-16 code units, but not
  // the server's, which counts characters.
  await form.getByLabel("New password", { exact: true }).fill("🔑🔑🔑🔑");
  await form.getByLabel("Confirm new password").fill("🔑🔑🔑🔑");
  await form.getByRole("button", { name: "Change password" }).click();
  await expect(form.getByRole("alert")).toContainText("New password:");

  await form.getByLabel("New password", { exact: true }).fill("linus-new-password");
  await form.getByLabel("Confirm new password").fill("linus-new-password");
  await form.getByRole("button", { name: "Change password" }).click();
  await expect(own.getByRole("status")).toHaveText(
    "Password changed. Every other browser is signed out.",
  );
  await own.reload();
  await expect(own.getByTestId("signed-in-as")).toHaveText("linus");

  await elsewhere.goto("/");
  await expect(elsewhere).toHaveURL(/\/sign-in/);
  await submitSignIn(elsewhere, { username: "linus", password: "linus-old-password" });
  await expect(elsewhere.getByRole("alert")).toBeVisible();
  await signIn(elsewhere, { username: "linus", password: "linus-new-password" });
  await other.close();
  await member.close();
});
