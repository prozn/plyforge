import { useQuery } from "@tanstack/react-query";
import { getListUsersQueryKey, listUsers } from "@/api/generated";
import type { User } from "@/api/generated/model";
import { API_PAGE_LIMIT, readAll } from "@/api/pages";

const NONE: readonly User[] = [];

/** Every User the viewer may see, read a page at a time. */
export function listAllUsers(signal?: AbortSignal): Promise<User[]> {
  return readAll((offset) => listUsers({ limit: API_PAGE_LIMIT, offset }, { signal }));
}

/**
 * Every User the viewer may see, for pickers that offer all of them. Under the Users
 * list's key, so whatever refreshes the list refreshes these.
 */
export function useUsers(): readonly User[] {
  const users = useQuery({
    queryKey: [...getListUsersQueryKey(), "all"],
    queryFn: ({ signal }) => listAllUsers(signal),
  });
  return users.data ?? NONE;
}
