import { expect, type Locator, type Page, test } from "@playwright/test";
import { admin, signIn } from "./admin";
import { CSRF, createTest } from "./fixtures";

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
    "Leaderboard",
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
  // The router matches paths whatever their case, and so does the picker.
  await page.goto("/settings/Books");
  await expect(picker(page).locator("option:checked")).toHaveText("Books");

  // The username menu stays in the header.
  await page.getByTestId("signed-in-as").click();
  await expect(page.getByTestId("user-menu").locator("a, button")).toHaveText([
    "Account",
    "Worker tokens",
    "API tokens",
    "Sign out",
  ]);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("user-menu")).toBeHidden();
});

/** Opens a page by `open`, waits for `ready` to show what it loaded, then checks it fits. */
async function expectPageToFit(page: Page, ready: Locator, open: () => Promise<void>) {
  await open();
  await expect(ready.first()).toBeVisible();
  await expectToFitTheScreen(page);
}

// The longest name an Engine may have, with no space to break it at.
const LONG_NAME = "Long".repeat(16);

test("on a phone every page fits the screen", async ({ page }) => {
  const repoUrl = process.env.PLYFORGE_E2E_REPO_URL;
  if (!repoUrl) throw new Error("PLYFORGE_E2E_REPO_URL is not set; run `just e2e`");
  await signIn(page);
  await createTest(page);
  const engine = await page.request.post("/api/v1/engines", {
    headers: CSRF,
    data: { name: LONG_NAME, repo_url: repoUrl, build_dir: "src" },
  });
  expect(engine.ok()).toBe(true);

  await expectPageToFit(page, page.getByRole("link", { name: LONG_NAME }), async () => {
    await openMenu(page);
    await page.getByRole("link", { name: "Settings" }).click();
  });
  await expectPageToFit(page, page.getByRole("heading", { name: LONG_NAME, level: 1 }), () =>
    page.getByRole("link", { name: LONG_NAME }).click(),
  );
  // The Engine page's other tabs, under the short names they take on a phone.
  for (const [tab, ready] of [
    ["Profiles & Networks", page.getByRole("heading", { name: /^Networks · / })],
    ["Defaults", page.getByTestId("layer-engine")],
  ] as const) {
    await expectPageToFit(page, ready, () => page.getByRole("link", { name: tab }).click());
  }
  for (const [section, ready] of [
    ["Books", page.getByText("No Books yet").or(page.getByRole("table"))],
    ["Test defaults", page.getByTestId("layer-instance")],
    ["Storage", page.getByRole("heading", { name: "Free disk space" })],
    ["Users", page.getByRole("heading", { name: "Accounts" })],
    ["Access", page.getByRole("switch", { name: "Public view" })],
    ["Audit log", page.getByTestId("audit-entry")],
  ] as const) {
    await expectPageToFit(page, ready, async () => {
      await picker(page).selectOption({ label: section });
    });
  }
  for (const [name, ready] of [
    ["Worker tokens", page.getByText("No worker tokens yet.").or(page.getByRole("table"))],
    ["Account", page.getByTestId("github-link")],
  ] as const) {
    await expectPageToFit(page, ready, async () => {
      await page.getByTestId("signed-in-as").click();
      await page.getByTestId("user-menu").getByRole("link", { name }).click();
    });
  }
  await expectPageToFit(page, page.getByTestId("tests-table"), async () => {
    await openMenu(page);
    await page.getByRole("link", { name: "Tests" }).click();
  });
  // The user page: its stats band, the Workers table and Recent tests' rows.
  await expectPageToFit(page, page.getByTestId("test-state"), async () => {
    await openMenu(page);
    await page.getByRole("link", { name: "Leaderboard" }).click();
    await page.getByRole("link", { name: admin.username, exact: true }).click();
  });
  await openMenu(page);
  await page.getByRole("link", { name: "Tests" }).click();
  await page.getByRole("link", { name: "New test" }).click();
  await page.getByLabel("Dev Engine").selectOption({ label: LONG_NAME });
  await expect(page.getByText(`${LONG_NAME} has no Presets.`)).toBeVisible();
  await expect(page.getByTestId("setting-games")).toBeVisible();
  await expectToFitTheScreen(page);
});

test("on a phone the test page stacks its panels and fits the screen", async ({ page }) => {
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
  // The Dev | Base table fits its panel rather than scrolling within it.
  const sides = page.getByTestId("side-settings");
  await expect(sides).toContainText("Revision");
  expect(
    await sides.evaluate((table) => {
      const container = table.parentElement;
      return container ? container.scrollWidth - container.clientWidth : 0;
    }),
  ).toBeLessThanOrEqual(0);
  await expectToFitTheScreen(page);
});

test("on a phone the tests table stacks each row to fit the screen", async ({ page }) => {
  await signIn(page);
  const testId = await createTest(page);
  await page.goto("/");
  const queued = page.getByRole("region", { name: "Queued" });
  const link = page.getByRole("link", { name: `#${testId}`, exact: true });
  await expect(queued.getByRole("link", { name: `#${testId}`, exact: true })).toBeVisible();

  const table = queued.getByTestId("tests-table");
  expect(await table.evaluate((box) => box.scrollWidth > box.clientWidth)).toBe(false);
  // Line 1 is the id beside the comparison; the type and then Planned stack under it.
  const row = queued.locator("tr").filter({ has: link });
  const comparison = await row.getByTestId("comparison").boundingBox();
  const type = await row.getByText("Fixed-games", { exact: true }).boundingBox();
  const planned = await row.getByTestId("planned").boundingBox();
  expect(comparison && type && planned).toBeTruthy();
  if (comparison && type && planned) {
    expect(type.y).toBeGreaterThanOrEqual(comparison.y + comparison.height - 1);
    expect(planned.y).toBeGreaterThanOrEqual(type.y + type.height - 1);
  }
  await expect(queued.locator("thead")).toBeHidden();
  await expectToFitTheScreen(page);
});
