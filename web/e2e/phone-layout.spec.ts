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

test("on a phone the navigation folds into a menu", async ({ page }) => {
  await signIn(page);
  await expect(page.getByRole("link", { name: "Engines" })).toBeHidden();

  await openMenu(page);
  await page.getByRole("link", { name: "Engines" }).click();

  await expect(page).toHaveURL(/\/engines$/);
  await expect(page.getByRole("link", { name: "Worker tokens" })).toBeHidden();
  await openMenu(page);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("link", { name: "Worker tokens" })).toBeHidden();
  await openMenu(page);
  await expect(page.getByText("Signed in as ada")).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign out", exact: true })).toBeVisible();
});

// Each page and the list it loads, measured once the list is on the page.
const PAGES = [
  { name: "Engines", list: "/api/v1/engines" },
  { name: "Worker tokens", list: "/api/v1/worker-tokens" },
  { name: "Tests", list: "/api/v1/tests" },
];

test("on a phone every page fits the screen", async ({ page }) => {
  await signIn(page);
  for (const { name, list } of PAGES) {
    await openMenu(page);
    const loaded = page.waitForResponse((r) => new URL(r.url()).pathname === list);
    await page.getByRole("link", { name }).click();
    await loaded;
    await expect(page.getByRole("button", { name: "Menu" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    await expectToFitTheScreen(page);
  }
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
