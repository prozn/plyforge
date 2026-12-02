import { expect, test } from "@playwright/test";
import { signIn } from "./admin";
import { createTest } from "./fixtures";

test("an admin invites a member, who joins and may control only their own tests", async ({
  page,
  browser,
}) => {
  await signIn(page);
  const testId = await createTest(page);
  await page.getByRole("link", { name: "People" }).click();
  await page.getByLabel("Role", { exact: true }).selectOption("member");
  await page.getByRole("button", { name: "Create Invite" }).click();
  const link = await page.getByRole("status").locator("pre").textContent();
  if (!link) throw new Error("no Invite link shown");

  const guest = await browser.newContext();
  const joiner = await guest.newPage();
  await joiner.goto(link);
  await expect(joiner.getByText("You're invited to join this instance as member.")).toBeVisible();
  await joiner.getByLabel("Username").fill("grace");
  await joiner.getByLabel("Password", { exact: true }).fill("grace-password");
  await joiner.getByLabel("Confirm password").fill("grace-password");
  await joiner.getByRole("button", { name: "Create account" }).click();
  await expect(joiner.getByTestId("signed-in-as")).toHaveText("grace");
  await expect(joiner.getByRole("link", { name: "People" })).toHaveCount(0);

  await joiner.goto(`/tests/${testId}`);
  await expect(joiner.getByText(`stub · #${testId}`, { exact: false })).toBeVisible();
  await expect(joiner.getByTestId("test-actions")).toHaveCount(0);
  await guest.close();
});
