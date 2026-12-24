// Live updates over Server-Sent Events, patched into the TanStack Query caches.
//
// Events carry no IDs and the server replays nothing, so each time a stream opens,
// including after the browser reconnects, the page refetches its REST snapshot.
// After that every event carries a whole REST model, typed from the generated client.
import type { QueryClient } from "@tanstack/react-query";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import {
  getGetDatagenRunQueryKey,
  getGetInstanceTotalsQueryKey,
  getGetTestHistoryQueryKey,
  getGetTestQueryKey,
  getGetTestWorkersQueryKey,
  getGetWorkerQueryKey,
  getGetWorkerTotalsQueryKey,
  getListDatagenRunAuditEntriesQueryKey,
  getListDatagenRunsQueryKey,
  getListTestAuditEntriesQueryKey,
  getListTestsQueryKey,
  getListWorkersQueryKey,
  getStreamDatagenRunEventsUrl,
  getStreamEventsUrl,
  getStreamTestEventsUrl,
} from "./generated";
import type {
  DatagenRun,
  DatagenRunPage,
  DatagenRunUpdated,
  ResultsPoint,
  SpsaSample,
  Test,
  TestDeleted,
  TestHistory,
  TestPage,
  TestUpdated,
  WorkerUpdated,
} from "./generated/model";

/** The part of the browser's EventSource that {@link subscribe} uses. */
export interface EventSourceLike {
  onopen: ((event: Event) => void) | null;
  onmessage: ((message: MessageEvent<string>) => void) | null;
  onerror: ((event: Event) => void) | null;
  readonly readyState: number;
  close(): void;
}

export type Connect = (url: string) => EventSourceLike;

// Same-origin, so the session cookie goes along.
const connectEventSource: Connect = (url) => new EventSource(url);
const EVENT_SOURCE_CLOSED = 2;
const POLL_MS = 30_000;
const POLLS_PER_RECONNECT = 4;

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

/** Whether a payload is a `test.deleted` event. */
export function isTestDeleted(value: unknown): value is TestDeleted {
  return (
    typeof value === "object" &&
    value !== null &&
    "type" in value &&
    value.type === "test.deleted" &&
    "test_id" in value &&
    typeof value.test_id === "number"
  );
}

/** Whether a payload is a `datagen_run.updated` event. */
export function isDatagenRunUpdated(value: unknown): value is DatagenRunUpdated {
  return (
    typeof value === "object" &&
    value !== null &&
    "type" in value &&
    value.type === "datagen_run.updated" &&
    "run" in value &&
    typeof value.run === "object"
  );
}

/** Whether a payload is a `worker.updated` event. */
export function isWorkerUpdated(value: unknown): value is WorkerUpdated {
  return (
    typeof value === "object" &&
    value !== null &&
    "type" in value &&
    value.type === "worker.updated" &&
    "worker_id" in value &&
    typeof value.worker_id === "string"
  );
}

/** What a test's stream, or the instance's, sends about tests. */
export type TestEvent = TestUpdated | TestDeleted;

function isTestEvent(value: unknown): value is TestEvent {
  return isTestUpdated(value) || isTestDeleted(value);
}

/** Everything the instance's stream sends. */
export type InstanceEvent = TestEvent | DatagenRunUpdated | WorkerUpdated;

function isInstanceEvent(value: unknown): value is InstanceEvent {
  return isTestEvent(value) || isDatagenRunUpdated(value) || isWorkerUpdated(value);
}

/**
 * Follows the stream at `url` until the returned function is called, handing on
 * the payloads `isEvent` accepts. The browser reconnects on its own and runs `refresh`
 * on every (re)connect. If the server refuses the stream, refresh every 30 seconds
 * while periodically attempting to reopen it.
 */
export function subscribe<T extends { type: string }>(
  url: string,
  handlers: {
    isEvent: (payload: unknown) => payload is T;
    refresh?: () => void;
    onEvent: (event: T) => void;
  },
  connect: Connect = connectEventSource,
): () => void {
  let polling: ReturnType<typeof setInterval> | undefined;
  let source = open();

  function open(): EventSourceLike {
    const stream = connect(url);
    stream.onopen = () => {
      clearInterval(polling);
      polling = undefined;
      handlers.refresh?.();
    };
    stream.onerror = () => {
      // EventSource reconnects on its own after a temporary disconnect.
      if (stream.readyState !== EVENT_SOURCE_CLOSED || polling !== undefined || !handlers.refresh)
        return;
      stream.close();
      let polls = 0;
      polling = setInterval(() => {
        handlers.refresh?.();
        polls += 1;
        if (polls === POLLS_PER_RECONNECT) {
          polls = 0;
          if (source.readyState === EVENT_SOURCE_CLOSED) source = open();
        }
      }, POLL_MS);
    };
    stream.onmessage = (message) => {
      let payload: unknown;
      try {
        payload = JSON.parse(message.data);
      } catch {
        return;
      }
      if (handlers.isEvent(payload)) handlers.onEvent(payload);
    };
    return stream;
  }

  return () => {
    clearInterval(polling);
    source.close();
  };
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

/**
 * The history with `point` added, unless it already reaches that many pairs, and with
 * the `samples` beyond the Iterations it already reaches.
 */
function withUpdate(
  history: TestHistory,
  point: ResultsPoint | null,
  samples: SpsaSample[],
): TestHistory {
  const last = history.points.at(-1);
  const newPoint = point && !(last && last.pairs >= point.pairs);
  const reached = history.samples.at(-1)?.iteration ?? 0;
  const newSamples = samples.filter((sample) => sample.iteration > reached);
  if (!newPoint && newSamples.length === 0) return history;
  return {
    points: newPoint ? [...history.points, point] : history.points,
    samples: [...history.samples, ...newSamples],
  };
}

/**
 * Keeps the cached test and its history, points and SPSA samples, current while the
 * stream is open, and its workers table and History, which events don't carry,
 * refetched as the test changes.
 */
export function followTest(
  queryClient: QueryClient,
  testId: number,
  connect?: Connect,
): () => void {
  const workers = throttledRefetch(queryClient, getGetTestWorkersQueryKey(testId));
  const entries = throttledRefetch(queryClient, getListTestAuditEntriesQueryKey(testId));
  const unsubscribe = subscribe(
    getStreamTestEventsUrl(testId),
    {
      isEvent: isTestEvent,
      refresh: () => {
        refetch(queryClient, getGetTestQueryKey(testId));
        refetch(queryClient, getGetTestHistoryQueryKey(testId));
        refetch(queryClient, getGetTestWorkersQueryKey(testId));
        refetch(queryClient, getListTestAuditEntriesQueryKey(testId));
      },
      onEvent: (event) => {
        if (event.type === "test.deleted") {
          // The refetch answers 404, which the page shows.
          refetch(queryClient, getGetTestQueryKey(testId));
          return;
        }
        const { test, point, samples } = event;
        workers.request();
        entries.request();
        patch<Test>(queryClient, getGetTestQueryKey(test.id), () => test);
        const historyKey = getGetTestHistoryQueryKey(test.id);
        if (point || samples.length > 0) {
          patch<TestHistory>(
            queryClient,
            historyKey,
            (history) => history && withUpdate(history, point, samples),
          );
        }
        // An event carries only its own report's samples. When two reports race, one
        // event can carry the other's, so a copy holding fewer than the test counts has
        // a gap that only a refetch fills.
        const history = queryClient.getQueryData<TestHistory>(historyKey);
        const counted = test.spsa_progress?.samples ?? 0;
        if (history && history.samples.length < counted) refetch(queryClient, historyKey);
      },
    },
    connect,
  );
  return () => {
    workers.stop();
    entries.stop();
    unsubscribe();
  };
}

/** The least time between two refetches of a query that the stream sets off. */
export const REFRESH_MS = 5000;

/**
 * Refetches the query now, or once {@link REFRESH_MS} has passed since the last time,
 * so a busy stream refetches it a few times a minute, not on every event.
 */
function throttledRefetch(queryClient: QueryClient, queryKey: readonly unknown[]) {
  let last = Number.NEGATIVE_INFINITY;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const run = () => {
    timer = undefined;
    last = Date.now();
    void queryClient.invalidateQueries({ queryKey });
  };
  return {
    request() {
      if (timer !== undefined) return;
      const wait = last + REFRESH_MS - Date.now();
      if (wait <= 0) run();
      else timer = setTimeout(run, wait);
    },
    stop() {
      clearTimeout(timer);
    },
  };
}

/**
 * Keeps every cached page of the test list, and the instance totals, current while
 * the stream is open.
 */
export function followInstance(queryClient: QueryClient, connect?: Connect): () => void {
  // A prefix of every page's key, so one call covers every cached page.
  const lists = getListTestsQueryKey();
  const totals = throttledRefetch(queryClient, getGetInstanceTotalsQueryKey());
  const unsubscribe = subscribe(
    getStreamEventsUrl(),
    {
      isEvent: isTestEvent,
      refresh: () => {
        refetch(queryClient, lists);
        refetch(queryClient, getGetInstanceTotalsQueryKey());
      },
      onEvent: (event) => {
        totals.request();
        if (event.type === "test.deleted") {
          queryClient.setQueriesData<TestPage>(
            { queryKey: lists },
            (page) =>
              page && { ...page, items: page.items.filter((item) => item.id !== event.test_id) },
          );
          void queryClient.invalidateQueries({ queryKey: lists });
          return;
        }
        const { test } = event;
        if (queryClient.isFetching({ queryKey: lists }) > 0) {
          refetch(queryClient, lists);
          return;
        }
        let shown = false;
        let moved = false;
        queryClient.setQueriesData<TestPage>({ queryKey: lists }, (page) => {
          const cached = page?.items.find((item) => item.id === test.id);
          if (!page || !cached) return page;
          shown = true;
          if (cached.state !== test.state) moved = true;
          return { ...page, items: page.items.map((item) => (item.id === test.id ? test : item)) };
        });
        // A new or newly finished test goes on the first page of its list, and a test
        // that changed state may belong on other pages, which only the server can lay
        // out. A running test the pages don't show stays off them.
        if (moved || (!shown && test.state !== "running")) {
          void queryClient.invalidateQueries({ queryKey: lists });
        }
      },
    },
    connect,
  );
  return () => {
    totals.stop();
    unsubscribe();
  };
}

/** Keeps the cached Datagen run current while its stream is open, and its History, which
 * events don't carry, refetched as the run changes. */
export function followDatagenRun(
  queryClient: QueryClient,
  runId: number,
  connect?: Connect,
): () => void {
  const key = getGetDatagenRunQueryKey(runId);
  const entriesKey = getListDatagenRunAuditEntriesQueryKey(runId);
  const entries = throttledRefetch(queryClient, entriesKey);
  const unsubscribe = subscribe(
    getStreamDatagenRunEventsUrl(runId),
    {
      isEvent: isDatagenRunUpdated,
      refresh: () => {
        refetch(queryClient, key);
        refetch(queryClient, entriesKey);
      },
      onEvent: ({ run }) => {
        entries.request();
        patch<DatagenRun>(queryClient, key, () => run);
      },
    },
    connect,
  );
  return () => {
    entries.stop();
    unsubscribe();
  };
}

/** Keeps every cached page of the Datagen list current while the stream is open. */
export function followDatagenRuns(queryClient: QueryClient, connect?: Connect): () => void {
  // A prefix of every page's key, so one call covers every cached page.
  const lists = getListDatagenRunsQueryKey();
  return subscribe(
    getStreamEventsUrl(),
    {
      isEvent: isDatagenRunUpdated,
      refresh: () => refetch(queryClient, lists),
      onEvent: ({ run }) => {
        if (queryClient.isFetching({ queryKey: lists }) > 0) {
          refetch(queryClient, lists);
          return;
        }
        let shown = false;
        // A new run is Pending, unless a worker took it before its first event.
        let isNew = run.state === "pending";
        queryClient.setQueriesData<DatagenRunPage>({ queryKey: lists }, (page) => {
          if (!page?.items.some((item) => item.id === run.id)) {
            // The first page lacks a run that belongs on it, the newest being first. Runs
            // created at once may be announced out of order.
            if (
              page?.offset === 0 &&
              (page.items.length === 0 || page.items.some((item) => item.id < run.id))
            ) {
              isNew = true;
            }
            return page;
          }
          shown = true;
          return { ...page, items: page.items.map((item) => (item.id === run.id ? run : item)) };
        });
        // Only a new run moves the pages.
        if (!shown && isNew) {
          void queryClient.invalidateQueries({ queryKey: lists });
        }
      },
    },
    connect,
  );
}

/**
 * Keeps the Workers table, its totals and, given `workerId`, that worker's page current
 * while the instance's stream is open. Events don't carry workers, and nearly any of
 * them, a report or a Block, may change one, so each refetches them, throttled.
 */
export function followWorkers(
  queryClient: QueryClient,
  workerId?: string,
  connect?: Connect,
): () => void {
  const keys = [
    getListWorkersQueryKey(),
    getGetWorkerTotalsQueryKey(),
    ...(workerId ? [getGetWorkerQueryKey(workerId)] : []),
  ];
  const refetches = keys.map((key) => throttledRefetch(queryClient, key));
  const unsubscribe = subscribe(
    getStreamEventsUrl(),
    {
      isEvent: isInstanceEvent,
      refresh: () => {
        for (const key of keys) refetch(queryClient, key);
      },
      onEvent: () => {
        for (const throttled of refetches) throttled.request();
      },
    },
    connect,
  );
  return () => {
    for (const throttled of refetches) throttled.stop();
    unsubscribe();
  };
}

/** Follows the instance's stream for the Workers pages while mounted. */
export function useLiveWorkers(workerId?: string) {
  const queryClient = useQueryClient();
  useEffect(() => followWorkers(queryClient, workerId), [queryClient, workerId]);
}

/** Follows one test's stream while the calling component is mounted. */
export function useLiveTest(testId: number) {
  const queryClient = useQueryClient();
  useEffect(() => followTest(queryClient, testId), [queryClient, testId]);
}

/** Follows one Datagen run's stream while the calling component is mounted. */
export function useLiveDatagenRun(runId: number) {
  const queryClient = useQueryClient();
  useEffect(() => followDatagenRun(queryClient, runId), [queryClient, runId]);
}

/** Follows the instance's stream for the Datagen list while mounted. */
export function useLiveDatagenRuns() {
  const queryClient = useQueryClient();
  useEffect(() => followDatagenRuns(queryClient), [queryClient]);
}

/** Follows the instance's stream while the calling component is mounted. */
export function useLiveTests() {
  const queryClient = useQueryClient();
  useEffect(() => followInstance(queryClient), [queryClient]);
}
