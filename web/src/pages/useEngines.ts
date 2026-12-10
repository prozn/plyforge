import { useQuery } from "@tanstack/react-query";
import { getListEnginesQueryKey, listEngines } from "@/api/generated";
import type { Engine, ListEnginesParams } from "@/api/generated/model";
import { API_PAGE_LIMIT, readAll } from "@/api/pages";

const NONE: readonly Engine[] = [];

type EngineFilter = Pick<ListEnginesParams, "archived">;

/** Every Engine matching `filter`, read a page at a time. */
export function listAllEngines(filter?: EngineFilter, signal?: AbortSignal): Promise<Engine[]> {
  return readAll((offset) => listEngines({ ...filter, limit: API_PAGE_LIMIT, offset }, { signal }));
}

/**
 * Every Engine matching `filter`, for pickers that offer all of them. Under the Engines
 * list's key, so whatever refreshes the list refreshes these.
 */
export function useEnginesQuery(filter?: EngineFilter) {
  return useQuery({
    queryKey: [...getListEnginesQueryKey(filter), "all"],
    queryFn: ({ signal }) => listAllEngines(filter, signal),
  });
}

/** `useEnginesQuery`'s Engines, or none until they are read. */
export function useEngines(filter?: EngineFilter): readonly Engine[] {
  return useEnginesQuery(filter).data ?? NONE;
}
