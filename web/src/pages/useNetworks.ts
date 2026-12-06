import { skipToken, useQuery } from "@tanstack/react-query";
import { getListNetworksQueryKey, listNetworks } from "@/api/generated";
import type { Network } from "@/api/generated/model";
import { API_PAGE_LIMIT, readAll } from "@/api/pages";

const NONE: readonly Network[] = [];

/** Every one of the Engine's Networks, deleted ones too, read a page at a time. */
function listAllNetworks(slug: string, signal?: AbortSignal): Promise<Network[]> {
  return readAll((offset) => listNetworks(slug, { limit: API_PAGE_LIMIT, offset }, { signal }));
}

/**
 * The Engine's Networks, deleted ones too, for picking its default or a side's Network
 * and naming the ones settings name; none while `slug` is undefined. Under the Engine's
 * Networks list's key, so whatever refreshes the list refreshes these.
 */
export function useNetworksQuery(slug: string | undefined) {
  return useQuery({
    queryKey: [...getListNetworksQueryKey(slug ?? ""), "all"],
    queryFn: slug === undefined ? skipToken : ({ signal }) => listAllNetworks(slug, signal),
  });
}

/** `useNetworksQuery`'s Networks, or none until they are read. */
export function useNetworks(slug: string | undefined): readonly Network[] {
  return useNetworksQuery(slug).data ?? NONE;
}
