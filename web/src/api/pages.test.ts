import { describe, expect, it, vi } from "vitest";
import { API_PAGE_LIMIT, readAll } from "./pages";

describe("readAll", () => {
  it("reads every page past the API's page limit", async () => {
    const all = Array.from({ length: API_PAGE_LIMIT * 2 + 50 }, (_, n) => n);
    const read = vi.fn(async (offset: number) => ({
      items: all.slice(offset, offset + API_PAGE_LIMIT),
      total: all.length,
    }));

    const items = await readAll(read);

    expect(items).toEqual(all);
    expect(read.mock.calls).toEqual([[0], [API_PAGE_LIMIT], [API_PAGE_LIMIT * 2]]);
  });

  it("stops on an exact multiple of the page size", async () => {
    const all = Array.from({ length: API_PAGE_LIMIT * 2 }, (_, n) => n);
    const read = vi.fn(async (offset: number) => ({
      items: all.slice(offset, offset + API_PAGE_LIMIT),
      total: all.length,
    }));

    const items = await readAll(read);

    expect(items).toEqual(all);
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("returns an empty list in one call when there are no items", async () => {
    const read = vi.fn(async () => ({ items: [] as number[], total: 0 }));

    expect(await readAll(read)).toEqual([]);
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("stops if a page comes back empty even when total claims more", async () => {
    const read = vi.fn(async (offset: number) => ({
      items: offset === 0 ? [1, 2] : [],
      total: 10,
    }));

    expect(await readAll(read)).toEqual([1, 2]);
    expect(read).toHaveBeenCalledTimes(2);
  });
});
