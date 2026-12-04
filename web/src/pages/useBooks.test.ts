import { afterEach, describe, expect, it, vi } from "vitest";
import type { Book } from "@/api/generated/model";
import { listAllBooks } from "./useBooks";

afterEach(() => {
  vi.unstubAllGlobals();
});

function book(n: number): Book {
  return {
    sha256: n.toString(16).padStart(64, "0"),
    name: `Book ${n}`,
    state: "live",
    variant: "standard",
    format: "epd",
    positions: 1,
    size: 1,
    plies: null,
    filename: null,
    added_by: "ada",
    added_at: "2026-01-01T12:00:00Z",
    deleted_by: null,
    deleted_at: null,
    in_use_by: [],
    defaults: [],
  };
}

describe("every Book", () => {
  it("is read page by page, past the API's page size", async () => {
    const all = Array.from({ length: 450 }, (_, n) => book(n));
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = new URL(String(input), "http://plyforge.test");
      const limit = Number(url.searchParams.get("limit"));
      const offset = Number(url.searchParams.get("offset"));
      return Response.json({
        items: all.slice(offset, offset + limit),
        total: all.length,
        limit,
        offset,
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const books = await listAllBooks();

    expect(books.map((b) => b.name)).toEqual(all.map((b) => b.name));
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});
