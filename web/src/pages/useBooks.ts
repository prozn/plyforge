import { useQuery } from "@tanstack/react-query";
import { getListBooksQueryKey, listBooks } from "@/api/generated";
import type { Book } from "@/api/generated/model";

// The most Books the API returns at once.
const PAGE = 200;
const NONE: readonly Book[] = [];

/** Every Book on the instance, deleted ones too, read a page at a time. */
export async function listAllBooks(signal?: AbortSignal): Promise<Book[]> {
  const books: Book[] = [];
  for (;;) {
    const page = await listBooks({ limit: PAGE, offset: books.length }, { signal });
    books.push(...page.items);
    if (page.items.length === 0 || books.length >= page.total) return books;
  }
}

/**
 * The instance's Books, deleted ones too, for picking a test's Book and naming the
 * ones settings name. Under the Books list's key, so whatever refreshes the list
 * refreshes these.
 */
export function useBooks(): readonly Book[] {
  const books = useQuery({
    queryKey: [...getListBooksQueryKey(), "all"],
    queryFn: ({ signal }) => listAllBooks(signal),
  });
  return books.data ?? NONE;
}
