// Reading every page of a list, for pickers that offer all of it.

// The most items the API returns at once.
export const API_PAGE_LIMIT = 200;

/** One page of a list, as the API returns it. */
interface Page<T> {
  items: T[];
  total: number;
}

/** Every item of a list, read `API_PAGE_LIMIT` at a time by `read(offset)`. */
export async function readAll<T>(read: (offset: number) => Promise<Page<T>>): Promise<T[]> {
  const items: T[] = [];
  for (;;) {
    const page = await read(items.length);
    items.push(...page.items);
    if (page.items.length === 0 || items.length >= page.total) return items;
  }
}
