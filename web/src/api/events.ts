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

function isTypedEvent(value: unknown): boolean {
  return (
    typeof value === "object" && value !== null && "type" in value && typeof value.type === "string"
  );
}

/**
 * Follows the stream at `url` until the returned function is called. The browser
 * reconnects on its own; `onOpen` runs on every (re)connect.
 */
export function subscribe<T extends { type: string }>(
  url: string,
  handlers: { onOpen?: () => void; onEvent: (event: T) => void },
  connect: Connect = connectEventSource,
): () => void {
  const source = connect(url);
  source.onopen = () => handlers.onOpen?.();
  source.onmessage = (message) => {
    let payload: T;
    try {
      // The server builds every event from its Pydantic models, which the generated
      // types mirror; the payload is trusted to match once it looks like an event.
      payload = JSON.parse(message.data);
    } catch {
      return;
    }
    if (isTypedEvent(payload)) handlers.onEvent(payload);
  };
  return () => source.close();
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
  return subscribe<TestUpdated>(
    getStreamTestEventsUrl(testId),
    {
      onOpen: () => {
        void queryClient.invalidateQueries({ queryKey: getGetTestQueryKey(testId) });
        void queryClient.invalidateQueries({ queryKey: getGetTestHistoryQueryKey(testId) });
      },
      onEvent: ({ test, point }) => {
        queryClient.setQueryData(getGetTestQueryKey(test.id), test);
        if (point) {
          queryClient.setQueryData<TestHistory>(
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
  const lists = { queryKey: getListTestsQueryKey() };
  return subscribe<TestUpdated>(
    getStreamEventsUrl(),
    {
      onOpen: () => void queryClient.invalidateQueries(lists),
      onEvent: ({ test }) => {
        let shown = false;
        queryClient.setQueriesData<TestPage>(lists, (page) => {
          if (!page?.items.some((item) => item.id === test.id)) return page;
          shown = true;
          return { ...page, items: page.items.map((item) => (item.id === test.id ? test : item)) };
        });
        // A new test, or one that moved onto a page: only the server knows where.
        if (!shown) void queryClient.invalidateQueries(lists);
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
