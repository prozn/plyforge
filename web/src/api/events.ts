// Live updates over Server-Sent Events, patched into the TanStack Query caches.
//
// Events carry no IDs and the server replays nothing, so each time a stream opens,
// including after the browser reconnects, the page refetches its REST snapshot.
// After that every event carries a whole REST model, typed from the generated client.
import type { QueryClient } from "@tanstack/react-query";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import {
  getGetTestHistoryQueryKey,
  getGetTestQueryKey,
  getListTestsQueryKey,
  getStreamEventsUrl,
  getStreamTestEventsUrl,
  type ResultsPoint,
  type Test,
  type TestHistory,
  type TestPage,
  type TestUpdated,
} from "./generated/plyforge";

/** The part of the browser's EventSource that {@link subscribe} uses. */
export interface EventSourceLike {
  onopen: ((event: Event) => void) | null;
  onmessage: ((message: MessageEvent<string>) => void) | null;
  close(): void;
}

export type Connect = (url: string) => EventSourceLike;

// Same-origin, so the session cookie goes along.
const connectEventSource: Connect = (url) => new EventSource(url);

/**
 * Whether a payload is a `test.updated` event. The server builds every event from
 * its Pydantic models, which the generated types mirror, so the `type` decides.
 */
export function isTestUpdated(value: unknown): value is TestUpdated {
  return (
    typeof value === "object" &&
    value !== null &&
    "type" in value &&
    value.type === "test.updated" &&
    "test" in value &&
    typeof value.test === "object"
  );
}

/**
 * Follows the stream at `url` until the returned function is called, handing on
 * the payloads `isEvent` accepts. The browser reconnects on its own; `onOpen` runs
 * on every (re)connect.
 */
export function subscribe<T extends { type: string }>(
  url: string,
  handlers: {
    isEvent: (payload: unknown) => payload is T;
    onOpen?: () => void;
    onEvent: (event: T) => void;
  },
  connect: Connect = connectEventSource,
): () => void {
  const source = connect(url);
  source.onopen = () => handlers.onOpen?.();
  source.onmessage = (message) => {
    let payload: unknown;
    try {
      payload = JSON.parse(message.data);
    } catch {
      return;
    }
    if (handlers.isEvent(payload)) handlers.onEvent(payload);
  };
  return () => source.close();
}

/**
 * Fetches the query afresh. A fetch already in flight may hold a snapshot from before
 * now, and invalidating alone would join a first load, so it is cancelled first.
 */
function refetch(queryClient: QueryClient, queryKey: readonly unknown[]) {
  void queryClient
    .cancelQueries({ queryKey })
    .then(() => queryClient.invalidateQueries({ queryKey }));
}

/**
 * Applies `update` to a cached query, unless a fetch is in flight: that snapshot may
 * predate the event and would overwrite it, so the fetch starts again instead.
 */
function patch<T>(
  queryClient: QueryClient,
  queryKey: readonly unknown[],
  update: (data: T | undefined) => T | undefined,
) {
  if (queryClient.isFetching({ queryKey }) > 0) {
    refetch(queryClient, queryKey);
  } else {
    queryClient.setQueryData<T>(queryKey, update);
  }
}

/** The history with `point` added, unless it already reaches that many pairs. */
function withPoint(history: TestHistory, point: ResultsPoint): TestHistory {
  const last = history.points.at(-1);
  if (last && last.pairs >= point.pairs) return history;
  return { points: [...history.points, point] };
}

/** Keeps the cached test and its history current while the stream is open. */
export function followTest(
  queryClient: QueryClient,
  testId: number,
  connect?: Connect,
): () => void {
  return subscribe(
    getStreamTestEventsUrl(testId),
    {
      isEvent: isTestUpdated,
      onOpen: () => {
        refetch(queryClient, getGetTestQueryKey(testId));
        refetch(queryClient, getGetTestHistoryQueryKey(testId));
      },
      onEvent: ({ test, point }) => {
        patch<Test>(queryClient, getGetTestQueryKey(test.id), () => test);
        if (point) {
          patch<TestHistory>(
            queryClient,
            getGetTestHistoryQueryKey(test.id),
            (history) => history && withPoint(history, point),
          );
        }
      },
    },
    connect,
  );
}

/** Keeps every cached page of the test list current while the stream is open. */
export function followInstance(queryClient: QueryClient, connect?: Connect): () => void {
  // A prefix of every page's key, so one call covers every cached page.
  const lists = getListTestsQueryKey();
  return subscribe(
    getStreamEventsUrl(),
    {
      isEvent: isTestUpdated,
      onOpen: () => refetch(queryClient, lists),
      onEvent: ({ test }) => {
        if (queryClient.isFetching({ queryKey: lists }) > 0) {
          refetch(queryClient, lists);
          return;
        }
        let shown = false;
        queryClient.setQueriesData<TestPage>({ queryKey: lists }, (page) => {
          if (!page?.items.some((item) => item.id === test.id)) return page;
          shown = true;
          return { ...page, items: page.items.map((item) => (item.id === test.id ? test : item)) };
        });
        // A new test goes on the first page, which only the server can lay out. A
        // running test the pages don't show stays off them.
        if (!shown && test.state === "pending") {
          void queryClient.invalidateQueries({ queryKey: lists });
        }
      },
    },
    connect,
  );
}

/** Follows one test's stream while the calling component is mounted. */
export function useLiveTest(testId: number) {
  const queryClient = useQueryClient();
  useEffect(() => followTest(queryClient, testId), [queryClient, testId]);
}

/** Follows the instance's stream while the calling component is mounted. */
export function useLiveTests() {
  const queryClient = useQueryClient();
  useEffect(() => followInstance(queryClient), [queryClient]);
}
