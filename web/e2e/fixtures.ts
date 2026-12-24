import { expect, type Page } from "@playwright/test";
import type { TestCreate } from "../src/api/generated/model";

export const CSRF = { "X-Plyforge-CSRF": "1" };

/**
 * Creates a test of the stub engine through the API, registering the engine first if
 * this instance doesn't have it yet, so a spec runs on its own: a Fixed-games test
 * unless `draft` says otherwise. Returns the test's ID. The page must be signed in.
 */
export async function createTest(
  page: Page,
  draft: Pick<TestCreate, "type" | "overrides"> = {},
): Promise<number> {
  await registerStub(page);
  const side = { engine: "stub", ref: "main" };
  // An SPSA test tunes one configuration, which plays both sides.
  const sides = draft.type === "spsa" ? { tuned: side } : { dev: side, base: side };
  const test = await page.request.post("/api/v1/tests", {
    headers: CSRF,
    data: {
      ...sides,
      ...(draft.type ? { type: draft.type } : {}),
      overrides: draft.overrides ?? { tc: "10+0.1", games: 100 },
    },
  });
  expect(test.ok()).toBe(true);
  return (await test.json()).id;
}

/**
 * Registers the stub engine if this instance doesn't have it yet, so a spec runs on its
 * own. The page must be signed in.
 */
export async function registerStub(page: Page): Promise<void> {
  const repoUrl = process.env.PLYFORGE_E2E_REPO_URL;
  if (!repoUrl) throw new Error("PLYFORGE_E2E_REPO_URL is not set; run `just e2e`");
  const api = page.request;
  const engines = await (await api.get("/api/v1/engines")).json();
  if (!engines.items.some((e: { slug: string }) => e.slug === "stub")) {
    const engine = await api.post("/api/v1/engines", {
      headers: CSRF,
      data: { name: "Stub", repo_url: repoUrl, build_dir: "src" },
    });
    expect(engine.ok()).toBe(true);
  }
}

/** Whether the page is no wider than the screen, so nothing scrolls sideways. */
export async function expectToFitTheScreen(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}
