import { expect, type Page, test } from "@playwright/test";
import { signIn } from "./admin";
import { createTest } from "./fixtures";

// An iPhone-sized screen. Signing in first also proves the sign-in page fits.
test.use({ viewport: { width: 390, height: 844 } });

/** Whether the page is no wider than the screen, so nothing scrolls sideways. */
async function expectToFitTheScreen(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

async function openMenu(page: Page) {
  await page.getByRole("button", { name: "Menu" }).click();
}

const picker = (page: Page) => page.getByLabel("Settings section");

test("on a phone the navigation folds into a menu", async ({ page }) => {
  await signIn(page);
  await expect(page.getByRole("link", { name: "Settings" })).toBeHidden();

  await openMenu(page);
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link")).toHaveText([
    "Tests",
    "Workers",
    "Settings",
  ]);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("link", { name: "Settings" })).toBeHidden();
  await openMenu(page);
  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page).toHaveURL(/\/settings\/engines$/);
  await expect(page.getByRole("button", { name: "Menu" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );

  // The Settings sidebar becomes a picker showing the current section.
  await expect(page.getByRole("navigation", { name: "Settings" })).toBeHidden();
  await expect(picker(page).locator("option:checked")).toHaveText("Engines");
  await picker(page).selectOption({ label: "Books" });
  await expect(page).toHaveURL(/\/settings\/books$/);
  await expect(picker(page).locator("option:checked")).toHaveText("Books");

  // The username menu stays in the header.
  await page.getByTestId("signed-in-as").click();
  await expect(page.getByTestId("user-menu").locator("a, button")).toHaveText([
    "Account",
    "Worker tokens",
    "Sign out",
  ]);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("user-menu")).toBeHidden();
});

/** Opens a page by `open` and waits for the list it loads, then checks it fits. */
async function expectPageToFit(page: Page, list: string, open: () => Promise<void>) {
  const loaded = page.waitForResponse((r) => new URL(r.url()).pathname === list);
  await open();
  await loaded;
  await expectToFitTheScreen(page);
}

test("on a phone every page fits the screen", async ({ page }) => {
  await signIn(page);
  await expectPageToFit(page, "/api/v1/engines", async () => {
    await openMenu(page);
    await page.getByRole("link", { name: "Settings" }).click();
  });
  for (const [section, list] of [
    ["Books", "/api/v1/books"],
    ["Test defaults", "/api/v1/instance/defaults/sprt"],
    ["Storage", "/api/v1/instance/storage"],
    ["Users", "/api/v1/users"],
    ["Audit log", "/api/v1/audit"],
  ] as const) {
    await expectPageToFit(page, list, async () => {
      await picker(page).selectOption({ label: section });
    });
  }
  for (const [name, list] of [
    ["Worker tokens", "/api/v1/worker-tokens"],
    ["Account", "/api/v1/me/sign-in-methods"],
  ] as const) {
    await expectPageToFit(page, list, async () => {
      await page.getByTestId("signed-in-as").click();
      await page.getByTestId("user-menu").getByRole("link", { name }).click();
    });
  }
  await expectPageToFit(page, "/api/v1/tests", async () => {
    await openMenu(page);
    await page.getByRole("link", { name: "Tests" }).click();
  });
  await page.getByRole("link", { name: "New test" }).click();
  await expect(page.getByTestId("setting-games")).toBeVisible();
  await expectToFitTheScreen(page);
});

test("on a phone the test page stacks the pentanomial chart below the stats", async ({ page }) => {
  await signIn(page);
  await page.goto(`/tests/${await createTest(page)}`);
  await expect(page.getByTestId("elo-chart")).toBeVisible();

  const stats = await page.getByTestId("test-stats").boundingBox();
  const chart = await page.getByTestId("pentanomial-chart").boundingBox();
  expect(stats).not.toBeNull();
  expect(chart).not.toBeNull();
  if (stats && chart) {
    expect(chart.y).toBeGreaterThanOrEqual(stats.y + stats.height);
    expect(chart.width).toBeGreaterThan(300);
  }
  await expectToFitTheScreen(page);
});

test("on a phone the tests table scrolls sideways inside its own box", async ({ page }) => {
  await signIn(page);
  const testId = await createTest(page);
  await page.goto("/");
  await expect(page.getByRole("link", { name: `#${testId}` })).toBeVisible();

  const table = page.getByTestId("tests-table").first();
  const scrolls = await table.evaluate((box) => box.scrollWidth > box.clientWidth);
  expect(scrolls).toBe(true);
  await expectToFitTheScreen(page);
});
