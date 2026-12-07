import { expect, type Page } from "@playwright/test";

// The first admin, created by sign-in.spec.ts; the other flows sign in as them.
export const admin = { username: "ada", password: "e2e-password-not-secret" };

/** Signs in as the admin, or as `account`. */
export async function signIn(page: Page, account = admin) {
  await submitSignIn(page, account);
  await expect(page.getByTestId("signed-in-as")).toHaveText(account.username);
}

/** Fills in and submits the sign-in form, whether or not it succeeds. */
export async function submitSignIn(page: Page, account: { username: string; password: string }) {
  await page.goto("/sign-in");
  await page.getByLabel("Username").fill(account.username);
  await page.getByLabel("Password").fill(account.password);
  await page.getByRole("button", { name: "Sign in" }).click();
}
