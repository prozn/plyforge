import { type APIRequestContext, expect, type Page, request } from "@playwright/test";
import type { SpsaParameter } from "../src/api/generated/model";
import { CSRF } from "./fixtures";

export type Perturbation = {
  id: number;
  pair_start: number;
  pair_count: number;
  parameters: { name: string; sign: number }[];
};
export type Batch = {
  id: number;
  test_id: number;
  pair_start: number;
  concurrency: number;
  perturbation: Perturbation | null;
};
// The stub engine's bench on `main`, which both sides of the test play.
const STUB_BENCH = 1234567;

/** Two parameters for an SPSA test to tune. */
export const SPSA_PARAMETERS: SpsaParameter[] = [
  { name: "Aggression", kind: "int", start: 100, min: 0, max: 200, c_end: 10, r_end: 0.002 },
  // Its r_end differs from Aggression's, so their normalised lines never coincide
  // and Scale, drawn last, can't hide Aggression's.
  { name: "Scale", kind: "float", start: 1, min: 0.5, max: 1.5, c_end: 0.05, r_end: 0.004 },
];

/**
 * A worker that speaks the protocol by hand, so the test decides when it reports. It has
 * `threads` CPUs that it can't pin to, and a new worker token of the page's account.
 */
export async function fakeWorker(
  page: Page,
  { name = "e2e-fake", threads = 1 } = {},
): Promise<APIRequestContext> {
  const token = await page.request.post("/api/v1/worker-tokens", {
    headers: CSRF,
    data: { label: name },
  });
  const worker = await request.newContext({
    baseURL: new URL(token.url()).origin,
    extraHTTPHeaders: {
      Authorization: `Bearer ${(await token.json()).token}`,
      "X-Plyforge-Worker-Id": crypto.randomUUID(),
      // PROTOCOL_VERSION in protocol/src/plyforge_protocol/__init__.py.
      "X-Plyforge-Protocol-Version": "21",
    },
  });
  const hello = await worker.post("/worker/hello", {
    data: {
      name,
      version: "0.0.0",
      capabilities: {
        os: "linux",
        arch: "x86_64",
        threads,
        tools: { git: "2.53.0", make: "4.4.1", gcc: "15.2.0" },
      },
    },
  });
  await expect(hello).toBeOK();
  return worker;
}

/** Benches the Batch as a worker does before playing it, at the stub's bench and 1M nps. */
export async function bench(worker: APIRequestContext, batch: Batch) {
  const slots = (value: number) => Array.from({ length: batch.concurrency }, () => value);
  const result = { nodes: slots(STUB_BENCH), nps: slots(1_000_000) };
  const reply = await worker.post(`/worker/batch/${batch.id}/bench`, {
    data: { dev: result, base: result },
  });
  expect(reply.ok()).toBe(true);
  expect((await reply.json()).action).toBe("play");
}

/**
 * A Batch of the given test. The oldest test with free pairs gets each Batch, and
 * other specs leave tests behind, so take Batches until one is of this test. The worker
 * has `threads` CPUs free, and plays the Batches `playing` on its others.
 */
export async function batchOf(
  worker: APIRequestContext,
  testId: number,
  { threads = 1, playing = [] }: { threads?: number; playing?: Batch[] } = {},
): Promise<Batch> {
  for (let attempt = 0; attempt < 50; attempt++) {
    const offer = await worker.post("/worker/batch", {
      data: { free: { threads }, playing: playing.map((batch) => batch.id) },
    });
    const batch: Batch | null = (await offer.json()).batch;
    if (batch === null) break;
    if (batch.test_id === testId) return batch;
  }
  throw new Error(`the worker was never offered a Batch of test ${testId}`);
}

export type DatagenBatch = { id: number; run_id: number; chunks: { index: number }[] };

/** A Batch of the given Datagen run, for a worker of one thread. As for `batchOf`, tests
 * other specs left behind may come first. */
export async function datagenBatchOf(
  worker: APIRequestContext,
  runId: number,
): Promise<DatagenBatch> {
  for (let attempt = 0; attempt < 50; attempt++) {
    const offer = await worker.post("/worker/batch", {
      data: { free: { threads: 1 }, playing: [] },
    });
    await expect(offer).toBeOK();
    const { batch } = await offer.json();
    if (batch === null) break;
    if (batch.kind === "datagen" && batch.run_id === runId) return batch;
  }
  throw new Error(`the worker was never offered a Batch of Datagen run ${runId}`);
}

/** Benches a datagen Batch of one thread, at the stub's bench. */
export async function benchDatagen(worker: APIRequestContext, batch: DatagenBatch) {
  const reply = await worker.post(`/worker/batch/${batch.id}/bench`, {
    data: { bench: { nodes: [STUB_BENCH], nps: [1_000_000] } },
  });
  await expect(reply).toBeOK();
}

/** A cumulative report of whole Perturbations, Dev winning every pair of each. */
export function perturbationsReport(perturbations: Perturbation[]) {
  const results = perturbations.map((p) => ({
    id: p.id,
    signs: Object.fromEntries(p.parameters.map(({ name, sign }) => [name, sign])),
    pentanomial: [0, 0, 0, 0, p.pair_count],
    wins: 2 * p.pair_count,
    losses: 0,
    draws: 0,
  }));
  const finished = perturbations.flatMap((p) =>
    Array.from({ length: p.pair_count }, (_, i) => p.pair_start + i),
  );
  const pairs = finished.length;
  return {
    finished: finished.join(","),
    pentanomial: [0, 0, 0, 0, pairs],
    wins: 2 * pairs,
    losses: 0,
    draws: 0,
    endings: { normal: 2 * pairs },
    perturbations: results,
  };
}
