import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { makeRun } from "@/testing/datagen";
import {
  type EventSourceLike,
  followDatagenRun,
  followDatagenRuns,
  followInstance,
  followTest,
  followWorkers,
  isTestUpdated,
  REFRESH_MS,
  subscribe,
} from "./events";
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
} from "./generated";
import type {
  DatagenRun,
  DatagenRunPage,
  DatagenRunUpdated,
  InstanceTotals,
  ResultsPoint,
  SpsaSample,
  Test,
  TestDeleted,
  TestHistory,
  TestPage,
  TestUpdated,
  TestWorkers,
} from "./generated/model";

/** Stands in for the browser's EventSource; the test plays the server. */
class FakeEventSource implements EventSourceLike {
  static last: FakeEventSource | undefined;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((message: MessageEvent<string>) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  readyState = 0;
  closed = false;

  constructor(readonly url: string) {
    FakeEventSource.last = this;
  }

  open() {
    this.readyState = 1;
    this.onopen?.(new Event("open"));
  }

  refuse() {
    this.readyState = 2;
    this.onerror?.(new Event("error"));
  }

  send(payload: unknown) {
    this.message(JSON.stringify(payload));
  }

  message(data: string) {
    this.onmessage?.(new MessageEvent("message", { data }));
  }

  close() {
    this.closed = true;
  }
}

function source(): FakeEventSource {
  const last = FakeEventSource.last;
  if (!last) throw new Error("nothing subscribed");
  return last;
}

const connect = (url: string) => new FakeEventSource(url);

function makeTest(overrides: Partial<Test> = {}): Test {
  return {
    id: 7,
    type: "fixed_games",
    state: "running",
    engine: "stub",
    base_engine: "stub",
    author: "ada",
    save_pgns: false,
    pgns: { games: 0, bytes: 0, deleted: false },
    dev_profile: "default",
    base_profile: "default",
    book: null,
    dev_network: null,
    base_network: null,
    dev: { ref: "patch", sha: "a".repeat(40), bench: 7654321, bench_typed: false },
    base: { ref: "main", sha: "b".repeat(40), bench: 1234567, bench_typed: false },
    tc: "10+0.1",
    reference_nps: 1_000_000,
    scale_method: "base",
    dev_threads: 1,
    base_threads: 1,
    dev_hash: null,
    base_hash: null,
    dev_options: "",
    base_options: "",
    syzygy: null,
    resign: null,
    draw: null,
    priority: 0,
    throughput: 100,
    games: 200,
    sprt: null,
    spsa: null,
    spsa_progress: null,
    verdict: null,
    results: { games: 0, wins: 0, losses: 0, draws: 0, pentanomial: [0, 0, 0, 0, 0] },
    endings: {
      normal: 12,
      adjudication: 0,
      time_forfeit: 0,
      illegal_move: 0,
      disconnect: 0,
      stall: 0,
      interrupted: 0,
    },
    stats: null,
    llr_trend: null,
    elo_trend: null,
    workers: 0,
    build_failing: false,
    eta_seconds: null,
    sources: {},
    overrides: {},
    preset: null,
    title: "",
    description: "",
    actions: [],
    created_at: "2026-01-01T12:00:00Z",
    finished_at: null,
    ...overrides,
  };
}

function point(pairs: number, at: string): ResultsPoint {
  return { at, pairs, elo: { value: 1.5, error: 20 }, llr: null, sprt_elo: null };
}

function updated(
  test: Test,
  latest: ResultsPoint | null = null,
  samples: SpsaSample[] = [],
): TestUpdated {
  return { type: "test.updated", test, point: latest, samples };
}

/** A running SPSA test whose history holds `samples` samples. */
function tuning(samples: number): Test {
  return makeTest({
    type: "spsa",
    spsa_progress: { iterations: 4 * samples, samples, parameters: [] },
  });
}

function sample(iteration: number, values: number[]): SpsaSample {
  return { iteration, games: 2 * iteration, at: "2026-01-01T12:00:00Z", values };
}

function deleted(testId: number): TestDeleted {
  return { type: "test.deleted", test_id: testId };
}

/**
 * A page watching `queryKey`, whose fetches the test answers. Fetch n returns
 * `snapshots[n]`: what the server held when that fetch began. Nothing answers until
 * `settle`, so a test can act while the first load is still on its way.
 */
function slowServer<T>(queryClient: QueryClient, queryKey: readonly unknown[], snapshots: T[]) {
  let fetches = 0;
  const answers: (() => void)[] = [];
  const observer = new QueryObserver<T>(queryClient, {
    queryKey,
    queryFn: () => {
      const snapshot = snapshots[Math.min(fetches++, snapshots.length - 1)];
      return new Promise<T>((resolve, reject) =>
        answers.push(() => (snapshot === undefined ? reject() : resolve(snapshot))),
      );
    },
  });
  const unsubscribe = observer.subscribe(() => {});
  return {
    /** Waits for `count` fetches, answers them all, and returns what the cache holds. */
    async settle(count: number) {
      await vi.waitFor(() => expect(fetches).toBe(count));
      for (const answer of answers) answer();
      await vi.waitFor(() => expect(observer.getCurrentResult().isFetching).toBe(false));
      unsubscribe();
      return queryClient.getQueryData(queryKey);
    },
  };
}

/**
 * A page watching `queryKey`, once its first load has arrived. Fetch n gets
 * `snapshots[n]` at once, the last one repeating.
 */
async function answeringServer<T>(
  queryClient: QueryClient,
  queryKey: readonly unknown[],
  snapshots: T[],
) {
  let fetches = 0;
  const observer = new QueryObserver<T>(queryClient, {
    queryKey,
    queryFn: async () => {
      const snapshot = snapshots[Math.min(fetches++, snapshots.length - 1)];
      if (snapshot === undefined) throw new Error("no snapshot to answer with");
      return snapshot;
    },
  });
  const stop = observer.subscribe(() => {});
  await vi.waitFor(() => expect(observer.getCurrentResult().isSuccess).toBe(true));
  return {
    data: () => observer.getCurrentResult().data,
    fetches: () => fetches,
    stop,
  };
}

describe("subscribe", () => {
  it("hands each event's parsed payload to the handler", () => {
    const events: TestUpdated[] = [];
    subscribe(
      "/api/v1/events",
      { isEvent: isTestUpdated, onEvent: (e) => events.push(e) },
      connect,
    );

    source().send(updated(makeTest()));

    expect(source().url).toBe("/api/v1/events");
    expect(events).toEqual([updated(makeTest())]);
  });

  it("tells the caller each time the stream opens, so it can refetch", () => {
    let opened = 0;
    subscribe(
      "/api/v1/events",
      { isEvent: isTestUpdated, refresh: () => opened++, onEvent: () => {} },
      connect,
    );

    source().open();
    source().open(); // the browser reconnected

    expect(opened).toBe(2);
  });

  it("polls the REST snapshot every 30 seconds when the server refuses a stream", async () => {
    const client = new QueryClient();
    const snapshot = await answeringServer(client, getGetTestQueryKey(7), [
      makeTest({ workers: 0 }),
      makeTest({ workers: 1 }),
      makeTest({ workers: 2 }),
    ]);
    vi.useFakeTimers();
    const unfollow = followTest(client, 7, connect);
    try {
      source().refuse();
      await vi.advanceTimersByTimeAsync(29_999);
      expect(snapshot.data()?.workers).toBe(0);
      await vi.advanceTimersByTimeAsync(1);
      expect(snapshot.data()?.workers).toBe(1);
      await vi.advanceTimersByTimeAsync(30_000);
      expect(snapshot.data()?.workers).toBe(2);
      unfollow();
      await vi.advanceTimersByTimeAsync(30_000);
      expect(snapshot.fetches()).toBe(3);
    } finally {
      unfollow();
      snapshot.stop();
      vi.useRealTimers();
      client.clear();
    }
  });

  it("resumes live updates when a later attempt opens a stream", async () => {
    vi.useFakeTimers();
    const refresh = vi.fn();
    const events: TestUpdated[] = [];
    const unsubscribe = subscribe(
      "/api/v1/events",
      { isEvent: isTestUpdated, refresh, onEvent: (event) => events.push(event) },
      connect,
    );
    try {
      const first = source();
      first.refuse();
      await vi.advanceTimersByTimeAsync(120_000);
      expect(refresh).toHaveBeenCalledTimes(4);
      expect(source()).not.toBe(first);

      source().open();
      source().send(updated(makeTest()));
      await vi.advanceTimersByTimeAsync(30_000);
      expect(events).toEqual([updated(makeTest())]);
      expect(refresh).toHaveBeenCalledTimes(5);
    } finally {
      unsubscribe();
      vi.useRealTimers();
    }
  });

  it("skips a message that isn't an event it was asked for", () => {
    const events: unknown[] = [];
    subscribe(
      "/api/v1/events",
      { isEvent: isTestUpdated, onEvent: (e) => events.push(e) },
      connect,
    );

    source().message("not json");
    source().send({ no: "type" });
    source().send({ type: "worker.updated", worker: {} });

    expect(events).toEqual([]);
  });

  it("closes the stream on unsubscribe", () => {
    const unsubscribe = subscribe(
      "/api/v1/events",
      { isEvent: isTestUpdated, onEvent: () => {} },
      connect,
    );

    unsubscribe();

    expect(source().closed).toBe(true);
  });
});

describe("followTest", () => {
  it("refetches the test and its history whenever the stream opens", async () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(getGetTestQueryKey(7), makeTest());
    queryClient.setQueryData(getGetTestHistoryQueryKey(7), { points: [], samples: [] });
    followTest(queryClient, 7, connect);

    source().open();

    expect(source().url).toBe("/api/v1/tests/7/events");
    await vi.waitFor(() => {
      expect(queryClient.getQueryState(getGetTestQueryKey(7))?.isInvalidated).toBe(true);
      expect(queryClient.getQueryState(getGetTestHistoryQueryKey(7))?.isInvalidated).toBe(true);
    });
  });

  it("replaces the cached test and adds the new history point", () => {
    const queryClient = new QueryClient();
    const first = point(10, "2026-01-01T12:00:00Z");
    queryClient.setQueryData(getGetTestQueryKey(7), makeTest());
    queryClient.setQueryData<TestHistory>(getGetTestHistoryQueryKey(7), {
      points: [first],
      samples: [],
    });
    followTest(queryClient, 7, connect);
    const later = makeTest({ state: "finished" });
    const second = point(20, "2026-01-01T12:01:00Z");

    source().send(updated(later, second));

    expect(queryClient.getQueryData(getGetTestQueryKey(7))).toEqual(later);
    expect(queryClient.getQueryData(getGetTestHistoryQueryKey(7))).toEqual({
      points: [first, second],
      samples: [],
    });
  });

  it("adds a point the history already has only once", () => {
    const queryClient = new QueryClient();
    const first = point(10, "2026-01-01T12:00:00Z");
    queryClient.setQueryData<TestHistory>(getGetTestHistoryQueryKey(7), {
      points: [first],
      samples: [],
    });
    followTest(queryClient, 7, connect);

    source().send(updated(makeTest(), first));

    expect(queryClient.getQueryData(getGetTestHistoryQueryKey(7))).toEqual({
      points: [first],
      samples: [],
    });
  });

  it("adds the SPSA samples the history lacks, each once", () => {
    const queryClient = new QueryClient();
    const [a, b, c] = [sample(4, [101, 1]), sample(8, [102, 0.98]), sample(12, [99, 1.01])];
    queryClient.setQueryData<TestHistory>(getGetTestHistoryQueryKey(7), {
      points: [],
      samples: [a],
    });
    followTest(queryClient, 7, connect);

    source().send(updated(makeTest(), null, [a])); // a replayed report
    source().send(updated(makeTest(), null, [b, c])); // one report, two Perturbations
    source().send(updated(makeTest(), null, [c]));

    expect(queryClient.getQueryData(getGetTestHistoryQueryKey(7))).toEqual({
      points: [],
      samples: [a, b, c],
    });
  });

  it("recovers the SPSA samples it missed while the stream was down", async () => {
    const queryClient = new QueryClient();
    const [a, b, c] = [sample(4, [101, 1]), sample(8, [102, 0.98]), sample(12, [99, 1.01])];
    const server = await answeringServer<TestHistory>(queryClient, getGetTestHistoryQueryKey(7), [
      { points: [], samples: [a] },
      { points: [], samples: [a, b, c] },
    ]);
    followTest(queryClient, 7, connect);
    source().send(updated(makeTest(), null, [a]));

    // The events for b and c were lost while the browser reconnected.
    source().open();

    await vi.waitFor(() => expect(server.data()).toEqual({ points: [], samples: [a, b, c] }));
    server.stop();
  });

  it("refetches the history when an event shows its SPSA samples have a gap", async () => {
    const queryClient = new QueryClient();
    const [a, b, c] = [sample(4, [101, 1]), sample(8, [102, 0.98]), sample(12, [99, 1.01])];
    const server = await answeringServer<TestHistory>(queryClient, getGetTestHistoryQueryKey(7), [
      { points: [], samples: [a] },
      { points: [], samples: [a, b, c] },
    ]);
    followTest(queryClient, 7, connect);

    // Two reports raced: b's event went out carrying c, so b never arrived.
    source().send(updated(tuning(3), null, [c]));

    await vi.waitFor(() => expect(server.data()).toEqual({ points: [], samples: [a, b, c] }));
    expect(server.fetches()).toBe(2);
    server.stop();
  });

  it("leaves a history that holds every SPSA sample alone", async () => {
    const queryClient = new QueryClient();
    const [a, b] = [sample(4, [101, 1]), sample(8, [102, 0.98])];
    const server = await answeringServer<TestHistory>(queryClient, getGetTestHistoryQueryKey(7), [
      { points: [], samples: [a] },
    ]);
    followTest(queryClient, 7, connect);

    source().send(updated(tuning(2), null, [b]));

    expect(server.data()).toEqual({ points: [], samples: [a, b] });
    await vi.waitFor(() => expect(server.fetches()).toBe(1));
    server.stop();
  });

  it("fetches again rather than patch a snapshot that is still on its way", async () => {
    const queryClient = new QueryClient();
    const first = point(10, "2026-01-01T12:00:00Z");
    const second = point(20, "2026-01-01T12:01:00Z");
    const server = slowServer<TestHistory>(queryClient, getGetTestHistoryQueryKey(7), [
      { points: [first], samples: [] },
      { points: [first, second], samples: [] },
    ]);
    followTest(queryClient, 7, connect);

    source().send(updated(makeTest(), second)); // arrives before the first fetch answers

    expect(await server.settle(2)).toEqual({ points: [first, second], samples: [] });
  });

  it("fetches again when the stream opens during a first load", async () => {
    const queryClient = new QueryClient();
    const before = makeTest({ state: "pending" });
    const after = makeTest({ state: "running" });
    const server = slowServer<Test>(queryClient, getGetTestQueryKey(7), [before, after]);
    followTest(queryClient, 7, connect);

    source().open(); // the first load began before the stream, so it may miss a change

    expect(await server.settle(2)).toEqual(after);
  });

  it("refetches the workers table as the test changes, at most once every few seconds", async () => {
    vi.useFakeTimers();
    try {
      const queryClient = new QueryClient();
      const table = (pairs: number): TestWorkers => ({
        workers: [
          {
            id: "0b5e4c3a-0000-4000-8000-000000000001",
            name: "box-1",
            owner: "ada",
            cpu: null,
            threads: 4,
            nps_factor: 1.25,
            compiler: null,
            pairs,
            status: "playing",
            block: null,
            disabled: null,
            last_report_at: "2026-01-01T12:00:00Z",
          },
        ],
      });
      const server = await answeringServer(queryClient, getGetTestWorkersQueryKey(7), [
        table(0),
        table(3),
        table(6),
      ]);
      followTest(queryClient, 7, connect);

      source().send(updated(makeTest()));
      await vi.waitFor(() => expect(server.data()).toEqual(table(3)));

      source().send(updated(makeTest()));
      await vi.advanceTimersByTimeAsync(0);
      expect(server.fetches()).toBe(2);

      await vi.advanceTimersByTimeAsync(REFRESH_MS);
      await vi.waitFor(() => expect(server.data()).toEqual(table(6)));
      server.stop();
    } finally {
      vi.useRealTimers();
    }
  });

  it("refetches the test's History when the stream opens and as the test changes", async () => {
    const queryClient = new QueryClient();
    const key = getListTestAuditEntriesQueryKey(7);
    const empty = { items: [], total: 0, limit: 50, offset: 0 };
    queryClient.setQueryData(key, empty);
    followTest(queryClient, 7, connect);

    source().open();
    await vi.waitFor(() => {
      expect(queryClient.getQueryState(key)?.isInvalidated).toBe(true);
    });
    queryClient.setQueryData(key, empty);
    source().send(updated(makeTest()));

    await vi.waitFor(() => {
      expect(queryClient.getQueryState(key)?.isInvalidated).toBe(true);
    });
  });

  it("fetches a deleted test again, so the page learns it is gone", async () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(getGetTestQueryKey(7), makeTest());
    followTest(queryClient, 7, connect);

    source().send(deleted(7));

    await vi.waitFor(() => {
      expect(queryClient.getQueryState(getGetTestQueryKey(7))?.isInvalidated).toBe(true);
    });
  });

  it("leaves a history it never fetched to the refetch", () => {
    const queryClient = new QueryClient();
    followTest(queryClient, 7, connect);

    source().send(updated(makeTest(), point(10, "2026-01-01T12:00:00Z")));

    expect(queryClient.getQueryData(getGetTestHistoryQueryKey(7))).toBeUndefined();
  });
});

describe("followInstance", () => {
  function page(...items: Test[]): TestPage {
    return { items, total: items.length, limit: 50, offset: 0 };
  }

  it("patches a test on every cached page of the list", () => {
    const queryClient = new QueryClient();
    const other = makeTest({ id: 8 });
    queryClient.setQueryData(getListTestsQueryKey(), page(other, makeTest()));
    followInstance(queryClient, connect);
    const later = makeTest({ results: { ...makeTest().results, games: 4 } });

    source().send(updated(later));

    expect(queryClient.getQueryData(getListTestsQueryKey())).toEqual(page(other, later));
    expect(queryClient.getQueryState(getListTestsQueryKey())?.isInvalidated).toBe(false);
  });

  it("takes a deleted test off every cached page and refetches the list", () => {
    const queryClient = new QueryClient();
    const other = makeTest({ id: 8 });
    queryClient.setQueryData(getListTestsQueryKey(), page(other, makeTest()));
    followInstance(queryClient, connect);

    source().send(deleted(7));

    expect(queryClient.getQueryData<TestPage>(getListTestsQueryKey())?.items).toEqual([other]);
    expect(queryClient.getQueryState(getListTestsQueryKey())?.isInvalidated).toBe(true);
  });

  it("refetches the list for a new test", () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(getListTestsQueryKey(), page(makeTest({ id: 8 })));
    followInstance(queryClient, connect);

    source().send(updated(makeTest({ id: 9, state: "pending" })));

    expect(queryClient.getQueryState(getListTestsQueryKey())?.isInvalidated).toBe(true);
  });

  it("fetches the list again rather than patch a page that is still on its way", async () => {
    const queryClient = new QueryClient();
    const later = makeTest({ results: { ...makeTest().results, games: 4 } });
    const server = slowServer<TestPage>(queryClient, getListTestsQueryKey(), [
      page(makeTest()),
      page(later),
    ]);
    followInstance(queryClient, connect);

    source().send(updated(later));

    expect(await server.settle(2)).toEqual(page(later));
  });

  it("fetches the list again when the stream opens during a first load", async () => {
    const queryClient = new QueryClient();
    const server = slowServer<TestPage>(queryClient, getListTestsQueryKey(), [
      page(),
      page(makeTest()),
    ]);
    followInstance(queryClient, connect);

    source().open();

    expect(await server.settle(2)).toEqual(page(makeTest()));
  });

  it("refetches the lists when a test they show changes state", async () => {
    const queryClient = new QueryClient();
    const active = getListTestsQueryKey({ state: ["running", "pending"] });
    const server = await answeringServer(queryClient, active, [page(makeTest()), page()]);
    followInstance(queryClient, connect);

    source().send(updated(makeTest({ state: "finished" })));

    await vi.waitFor(() => expect(server.data()).toEqual(page()));
    server.stop();
  });

  it("refetches the lists for a finished test they don't show", async () => {
    const queryClient = new QueryClient();
    const finished = getListTestsQueryKey({ state: ["finished"] });
    const done = makeTest({ id: 3, state: "finished" });
    const server = await answeringServer(queryClient, finished, [page(), page(done)]);
    followInstance(queryClient, connect);

    source().send(updated(done));

    await vi.waitFor(() => expect(server.data()).toEqual(page(done)));
    server.stop();
  });

  it("refetches the totals as tests change, at most once every few seconds", async () => {
    vi.useFakeTimers();
    try {
      const queryClient = new QueryClient();
      const totals = (workers_playing: number): InstanceTotals => ({
        workers_connected: 2,
        workers_playing,
        threads_busy: 4 * workers_playing,
        threads_total: 8,
        games_per_minute: 7.5 * workers_playing,
        tests_running: 1,
        webhooks_auto_disabled: null,
      });
      const server = await answeringServer(queryClient, getGetInstanceTotalsQueryKey(), [
        totals(0),
        totals(1),
        totals(2),
      ]);
      followInstance(queryClient, connect);

      source().send(updated(makeTest()));
      await vi.waitFor(() => expect(server.data()).toEqual(totals(1)));

      // Within the window: no refetch now, one when it ends.
      source().send(updated(makeTest()));
      source().send(updated(makeTest()));
      await vi.advanceTimersByTimeAsync(0);
      expect(server.fetches()).toBe(2);

      await vi.advanceTimersByTimeAsync(REFRESH_MS);
      await vi.waitFor(() => expect(server.data()).toEqual(totals(2)));
      expect(server.fetches()).toBe(3);
      server.stop();
    } finally {
      vi.useRealTimers();
    }
  });

  it("leaves the list alone for a running test it doesn't show", () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(getListTestsQueryKey(), page(makeTest({ id: 8 })));
    followInstance(queryClient, connect);

    source().send(updated(makeTest({ id: 3, state: "running" })));

    expect(queryClient.getQueryState(getListTestsQueryKey())?.isInvalidated).toBe(false);
  });
});

describe("followWorkers", () => {
  const WORKER = "0b7c9a52-5d0e-4c8e-9a43-0f1d2b3c4d5e";

  it("refetches the table, the totals and the worker page whenever the stream opens", async () => {
    const queryClient = new QueryClient();
    const keys = [
      getListWorkersQueryKey({ section: "active" }),
      getGetWorkerTotalsQueryKey(),
      getGetWorkerQueryKey(WORKER),
    ];
    const servers = await Promise.all(
      keys.map((key) => answeringServer(queryClient, key, ["before", "after"])),
    );
    followWorkers(queryClient, WORKER, connect);

    source().open();

    for (const server of servers) {
      await vi.waitFor(() => expect(server.data()).toBe("after"));
      server.stop();
    }
  });

  it("refetches as workers and tests change, at most once every few seconds", async () => {
    vi.useFakeTimers();
    try {
      const queryClient = new QueryClient();
      const server = await answeringServer(queryClient, getGetWorkerQueryKey(WORKER), [0, 1, 2]);
      followWorkers(queryClient, WORKER, connect);

      source().send({ type: "worker.updated", worker_id: WORKER });
      await vi.waitFor(() => expect(server.data()).toBe(1));

      // Within the window: no refetch now, one when it ends.
      source().send(updated(makeTest()));
      source().send({ type: "worker.updated", worker_id: WORKER });
      await vi.advanceTimersByTimeAsync(0);
      expect(server.fetches()).toBe(2);

      await vi.advanceTimersByTimeAsync(REFRESH_MS);
      await vi.waitFor(() => expect(server.data()).toBe(2));
      expect(server.fetches()).toBe(3);
      server.stop();
    } finally {
      vi.useRealTimers();
    }
  });
});

function runUpdated(run: DatagenRun): DatagenRunUpdated {
  return { type: "datagen_run.updated", run };
}

describe("followDatagenRun", () => {
  it("refetches the run whenever the stream opens", async () => {
    const queryClient = new QueryClient();
    const key = getGetDatagenRunQueryKey(7);
    const server = await answeringServer(queryClient, key, ["before", "after"]);
    followDatagenRun(queryClient, 7, connect);

    expect(source().url).toBe("/api/v1/datagen-runs/7/events");
    source().open();

    await vi.waitFor(() => expect(server.data()).toBe("after"));
    server.stop();
  });

  it("replaces the cached run as its Chunks are accepted", () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(getGetDatagenRunQueryKey(7), makeRun());
    followDatagenRun(queryClient, 7, connect);
    const later = makeRun({ chunks: 3, positions: 102_600 });

    source().send(runUpdated(later));

    expect(queryClient.getQueryData(getGetDatagenRunQueryKey(7))).toEqual(later);
  });

  it("refetches the run's History as the run changes", () => {
    const queryClient = new QueryClient();
    const key = getListDatagenRunAuditEntriesQueryKey(7, { limit: 25, offset: 0 });
    queryClient.setQueryData(key, { items: [], total: 0, limit: 25, offset: 0 });
    const stop = followDatagenRun(queryClient, 7, connect);

    source().send(runUpdated(makeRun({ state: "paused" })));

    expect(queryClient.getQueryState(key)?.isInvalidated).toBe(true);
    stop();
  });
});

describe("followDatagenRuns", () => {
  const page = (...items: DatagenRun[]): DatagenRunPage => ({
    items,
    total: items.length,
    limit: 50,
    offset: 0,
  });
  const key = getListDatagenRunsQueryKey({ limit: 50, offset: 0 });

  function following(...items: DatagenRun[]) {
    const queryClient = new QueryClient();
    queryClient.setQueryData(key, page(...items));
    followDatagenRuns(queryClient, connect);
    return {
      runs: () => queryClient.getQueryData<DatagenRunPage>(key)?.items,
      stale: () => queryClient.getQueryState(key)?.isInvalidated,
    };
  }

  it("patches a run the list shows, leaving the others and the tests' events alone", () => {
    const other = makeRun({ id: 8 });
    const list = following(other, makeRun());
    const later = makeRun({ state: "finished", eta_seconds: null });

    source().send(updated(makeTest()));
    source().send(runUpdated(later));

    expect(list.runs()).toEqual([other, later]);
    expect(list.stale()).toBe(false);
  });

  it("refetches the list for a new run", () => {
    const list = following(makeRun());

    source().send(runUpdated(makeRun({ id: 9, state: "pending" })));

    expect(list.stale()).toBe(true);
  });

  it("refetches the list for a new run a worker took before its first event", () => {
    const list = following(makeRun());

    source().send(runUpdated(makeRun({ id: 9, state: "running" })));

    expect(list.stale()).toBe(true);
  });

  it.each(["pending", "running"] as const)(
    "refetches the list for a new %s run announced after a newer one",
    (state) => {
      const list = following(makeRun({ id: 11 }), makeRun({ id: 9 }));

      source().send(runUpdated(makeRun({ id: 10, state })));

      expect(list.stale()).toBe(true);
    },
  );

  it("refetches a later page for a new run, which moves it along", () => {
    const queryClient = new QueryClient();
    const second = getListDatagenRunsQueryKey({ limit: 1, offset: 1 });
    queryClient.setQueryData(second, { ...page(makeRun()), total: 2, limit: 1, offset: 1 });
    followDatagenRuns(queryClient, connect);

    source().send(runUpdated(makeRun({ id: 9, state: "pending" })));

    expect(queryClient.getQueryState(second)?.isInvalidated).toBe(true);
  });

  it("leaves the list alone for a running run on another page", () => {
    const list = following(makeRun());

    source().send(runUpdated(makeRun({ id: 1 })));

    expect(list.stale()).toBe(false);
  });
});
