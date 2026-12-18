import { expect, test } from "@playwright/test";
import { signIn } from "./admin";
import { CSRF, createTest } from "./fixtures";

test("visitors and pending accounts browse the Public view without member controls", async ({
  page,
  browser,
}) => {
  await signIn(page);
  const testId = await createTest(page);
  const visitorContext = await browser.newContext();
  const visitor = await visitorContext.newPage();
  const settings = "/api/v1/instance/settings";

  try {
    await visitor.goto(`/tests/${testId}`);
    await expect(visitor).toHaveURL(/\/sign-in\?/);
    await expect(visitor.locator('meta[name="robots"]')).toHaveAttribute("content", "noindex");

    await page.goto("/settings/access");
    await page.getByRole("switch", { name: "Public view" }).click();
    await expect(page.getByRole("switch", { name: "Public view" })).toBeChecked();
    await expect(
      await page.request.patch(settings, {
        headers: CSRF,
        data: { open_registration: true },
      }),
    ).toBeOK();

    await visitor.goto(`/tests/${testId}`);
    await expect(visitor.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(visitor.getByRole("link", { name: "Sign in" })).toBeVisible();
    await expect(visitor.getByRole("link", { name: "Settings" })).toHaveCount(0);
    await expect(visitor.getByRole("link", { name: "Clone" })).toHaveCount(0);
    await expect(visitor.getByTestId("test-actions")).toHaveCount(0);
    await expect(visitor.getByTestId("test-history")).toHaveCount(0);

    await visitor.getByRole("link", { name: "Engines" }).click();
    await visitor.getByRole("link", { name: "Stub" }).click();
    await expect(visitor).toHaveURL(/\/engines\/stub$/);
    await expect(visitor.getByRole("heading", { name: "Repository" })).toBeVisible();
    await visitor.getByRole("link", { name: "Build profiles & Networks" }).click();
    await expect(visitor).toHaveURL(/\/engines\/stub\?tab=builds$/);
    await expect(visitor.getByRole("heading", { name: /^Networks · / })).toBeVisible();
    await visitor.getByRole("link", { name: "Default settings" }).click();
    const throughput = visitor.getByTestId("layer-setting-throughput");
    await expect(throughput.getByTestId("source-tag")).toHaveText("Instance");
    await expect(throughput.getByText("100", { exact: true })).toBeVisible();
    await expect(visitor.getByRole("link", { name: "New test" })).toHaveCount(0);
    await visitor.getByRole("link", { name: "Books" }).click();
    await expect(visitor.getByRole("heading", { name: "Books" })).toBeVisible();

    await expect(
      await visitor.request.post("/auth/register", {
        headers: CSRF,
        data: { username: "public-view-pending", password: "e2e-pending-password" },
      }),
    ).toBeOK();
    await visitor.goto(`/tests/${testId}`);
    await expect(visitor.getByTestId("signed-in-as")).toHaveCount(0);
    await visitor.getByRole("link", { name: "Awaiting approval" }).click();
    await expect(visitor.getByRole("heading", { name: "Awaiting approval" })).toBeVisible();
    await visitor.getByRole("link", { name: "Public view" }).click();
    await expect(visitor.getByRole("link", { name: `#${testId}`, exact: true })).toBeVisible();

    await visitor.goto("/account");
    await expect(visitor).toHaveURL(/\/awaiting-approval$/);
  } finally {
    await visitorContext.close();
    await page.request.patch(settings, {
      headers: CSRF,
      data: { public_view: false, open_registration: false },
    });
    await page.request.delete("/api/v1/users/public-view-pending", { headers: CSRF });
    await page.request.delete(`/api/v1/tests/${testId}`, { headers: CSRF });
  }
});
