import { expect, type Page } from "@playwright/test";

// The first admin, created by sign-in.spec.ts; the other flows sign in as them.
export const admin = { username: "ada", password: "e2e-password-not-secret" };

export async function signIn(page: Page) {
  await page.goto("/sign-in");
  await page.getByLabel("Username").fill(admin.username);
  await page.getByLabel("Password").fill(admin.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("signed-in-as")).toHaveText(admin.username);
}
