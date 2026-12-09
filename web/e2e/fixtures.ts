import { expect, type Page } from "@playwright/test";
import type {
  MatchTestCreateType,
  SharedSettings,
  SidedSettings,
} from "../src/api/generated/model";

export const CSRF = { "X-Plyforge-CSRF": "1" };

type DraftInput =
  | { type?: MatchTestCreateType; overrides?: SidedSettings }
  | { type: "spsa"; overrides?: SharedSettings };

/**
 * Creates a test of the stub engine through the API, registering the engine first if
 * this instance doesn't have it yet, so a spec runs on its own: a Fixed-games test
 * unless `draft` says otherwise. Returns the test's ID. The page must be signed in.
 */
export async function createTest(page: Page, draft: DraftInput = {}): Promise<number> {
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
  const data =
    draft.type === "spsa"
      ? {
          type: "spsa",
          engine: "stub",
          ref: "main",
          overrides: draft.overrides ?? {},
        }
      : {
          dev: { engine: "stub", ref: "main" },
          base: { engine: "stub", ref: "main" },
          ...(draft.type ? { type: draft.type } : {}),
          overrides: draft.overrides ?? { tc: "10+0.1", games: 100 },
        };
  const test = await api.post("/api/v1/tests", { headers: CSRF, data });
  expect(test.ok()).toBe(true);
  return (await test.json()).id;
}
