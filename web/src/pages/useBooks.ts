import { useQuery } from "@tanstack/react-query";
import { getListBooksQueryKey, listBooks } from "@/api/generated";
import type { Book } from "@/api/generated/model";
import { API_PAGE_LIMIT, readAll } from "@/api/pages";

const NONE: readonly Book[] = [];

/** Every Book on the instance, deleted ones too, read a page at a time. */
export function listAllBooks(signal?: AbortSignal): Promise<Book[]> {
  return readAll((offset) => listBooks({ limit: API_PAGE_LIMIT, offset }, { signal }));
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
