import { afterEach, describe, expect, it, vi } from "vitest";
import type { Engine } from "@/api/generated/model";
import { pagedResponse } from "@/api/pagedResponse";
import { listAllEngines } from "./useEngines";

afterEach(() => {
  vi.unstubAllGlobals();
});

function engine(n: number): Engine {
  return {
    slug: `engine-${n}`,
    name: `Engine ${n}`,
    repo_url: `https://example.com/engine-${n}.git`,
    build_profiles: [],
    default_base_ref: "main",
    reference_nps: 1_000_000,
    datagen_command: null,
    datagen_extra_args: "",
    datagen_build_profile: null,
    archived_at: null,
    credential_set_at: null,
    forks: [],
    presets: [],
    owners: ["ada"],
    tests: { last_created_at: null, running: 0, queued: 0, total: 0 },
  };
}

describe("every Engine", () => {
  it("is read page by page, past the API's page size, forwarding filters", async () => {
    const all = Array.from({ length: 450 }, (_, n) => engine(n));
    const seen: URL[] = [];
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = new URL(String(input), "http://plyforge.test");
      seen.push(url);
      return pagedResponse(url, all);
    });
    vi.stubGlobal("fetch", fetchMock);

    const engines = await listAllEngines({ archived: false });

    expect(engines.map((e) => e.slug)).toEqual(all.map((e) => e.slug));
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(seen.every((url) => url.searchParams.get("archived") === "false")).toBe(true);
  });
});
