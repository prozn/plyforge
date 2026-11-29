# Generating a typed TypeScript client from FastAPI

Research for [#17](https://github.com/prozn/plyforge/issues/17). The decision itself belongs to [#9 Choose the tech stack](https://github.com/prozn/plyforge/issues/9).
Researched 2026-11-26.

**Question:** which tool should generate the SPA's typed TypeScript client from FastAPI's OpenAPI schema, and is that toolchain healthy enough to bet v1 on?

**Short answer:** use **Orval** (`client: 'fetch'`, plus the TanStack Query output for whichever framework we pick). Of the candidates it is the healthiest: several active maintainers, weekly releases, and a low open-issue count. It handled everything Pydantic v2 emits in a hands-on test. It has one known incompatibility: it rejects FastAPI's SSE `itemSchema` unless a small input transformer removes it first. The `openapi-typescript` + `openapi-fetch` pair, the obvious "types only" choice a year ago, is **no longer maintained** (since 2026-09-19). That is exactly the risk the user raised, so maintenance health counts heavily below.

## 1. Maintenance health (as of 2026-11-26)

Numbers come from the GitHub API (`gh api repos/...`) and the npm registry (`npm view ... time`).

| Tool | Latest release | Cadence (2026) | Who maintains it | Open issues | Verdict |
|---|---|---|---|---|---|
| `openapi-typescript` / `openapi-fetch` | 7.13.0 / 0.17.0, 2026-02-11 | none since Feb | **Officially in maintenance mode, no further updates, including security fixes** ([#2874](https://github.com/openapi-ts/openapi-typescript/issues/2874), drwpow, 2026-09-19). The maintainer explicitly ruled out handing it on. Since March, only Renovate bot commits. | 288 | **Dead.** Avoid. |
| `@hey-api/openapi-ts` | 0.99.0, 2026-06-22 | about weekly until June, then nothing stable | Effectively one person: mrlubos wrote 78 of the last 100 commits. No commit on `main` since 2026-09-30. Issues since 2026-10-01: 46 opened, 6 closed. A recent commit adds funding requests ([#4380](https://github.com/hey-api/hey-api/pull/4380)). Still 0.x after 2.5 years, and minor versions are its breaking-change channel (0.50 in Jul 2024 to 0.99 in Jun 2026). | 683 | Technically strong, but **stalled and dependent on one maintainer**. |
| **Orval** | **8.49.0, 2026-11-22** | weekly (8.42 to 8.49 between Oct 13 and Nov 22) | Several people: the top five committers in the last 100 commits are artnikbrothers 24, melloware 16, soartec-lab 14, rvitaliy 10, idealser 9. Since 2026-09-01, 230 issues filed and 209 closed. | 26 | **Healthy.** Majors are rare and spaced out: v6 in 2021-09, v7 in 2024-07, v8 in 2026-01. |
| Kubb | 5.28.0 (core), 2026-11-26; `@kubb/plugin-ts` 6.0.2, released today | several releases a day | One person: stijnvanhulle wrote 88 of the last 100 commits. Plugins moved to a separate repo ([kubb-labs/plugins](https://github.com/kubb-labs/plugins)), now on a different major from core. v4 to v5 (2026-08-17) changed the config shape; the v4 `input: {path}` form is now a hard error. | 5 | Active but **churning heavily**, with one maintainer. |
| OpenAPI Generator `typescript-fetch` | v7.28.0, 2026-11-26 | monthly | Large Java project with many contributors | 5,909 (all generators combined) | Will not go away, but OAS 3.1 support is weak (see §2). |
| *openapi-typesafe* (successor fork proposed in #2874) | – | – | Created 2026-11-03, 18 stars | – | Too new to rely on. |

## 2. Compatibility with what FastAPI actually emits

### The probe

I generated a schema from a probe app on **FastAPI 0.165.0, Pydantic 2.14.4, Python 3.14.4**. It covered:

- `str | None` fields
- A `Field(discriminator="kind")` union of two models
- A model with a `@computed_field` used in both a request and a response, which forces separate `-Input`/`-Output` schemas
- A native SSE endpoint (`response_class=EventSourceResponse` with `AsyncIterable[TestProgress]`)

I ran each generator on it and type-checked the output with `tsc --strict`.

What FastAPI emits:

- `"openapi": "3.1.0"`.
- Nullable fields come out as `anyOf: [{type: string}, {type: null}]`.
- Discriminated unions come out as `oneOf` + `discriminator.mapping`. A `Literal` discriminator that has a default is **not** in `required`.
- When input and output schemas differ, components get the suffixes `Batch-Input`/`Batch-Output` and `TimeControl-Input`/`TimeControl-Output`. `separate_input_output_schemas=False` on `FastAPI()` turns this off.
- **SSE:** since FastAPI 0.135.0 (2026-03-01; JSON Lines streaming came in 0.134.0), `fastapi/openapi/utils.py` emits
  `content: {"text/event-stream": {"itemSchema": {properties: {data: {type: string, contentMediaType: "application/json", contentSchema: {$ref: TestProgress}}, event, id, retry}}}}`.
  The `itemSchema` keyword is **OpenAPI 3.2** syntax, but the document still declares 3.1.0. Strict 3.1 validators reject it. The payload model is still emitted under `components.schemas`.

### Results

| Tool | Runs on raw FastAPI schema? | `X \| null` | Discriminated union | `-Input`/`-Output` | SSE | `tsc --strict` |
|---|---|---|---|---|---|---|
| openapi-typescript 7.13 | yes | ✅ | plain union, `kind` optional | keeps the names `"Batch-Input"` | `"text/event-stream": unknown` | ✅ |
| Hey API 0.99 | yes | ✅ | ✅ intersects so `kind` is **required** in the union (best narrowing) | `BatchInput`/`BatchOutput` (+ `...Writable`) | generates an `sse.get` client returning `ServerSentEventsResult`, but the event type is `unknown` | ✅ |
| **Orval 8.49** | **no**: `🛑 OpenAPI spec validation failed: Property itemSchema is not expected to be here` | ✅ | plain union, `kind?: 'sprt'` (still narrows with `===`) | `BatchInput`/`BatchOutput`; `computed_field` becomes `readonly label` | after the workaround below: an ordinary function that reads `res.text()` (wrong for a stream, so don't call it) | ✅ |
| Kubb 5.28 + plugin-ts 6.0 | yes, with a warning | ✅ | intersection with required `kind` | ✅ | not typed | (types only) |
| OpenAPI Generator 7.28 `typescript-fetch` | **no** without `--skip-validate-spec` (`itemSchema is unexpected`) | ✅ | `{kind:'fixed'} & FixedGames \| …` plus runtime (de)serialisers | ✅ | not typed | ✅ (but generates 1,892 lines of runtime mappers) |

### The Orval SSE problem

Orval's history here:

- The problem was reported in [orval#3072](https://github.com/orval-labs/orval/issues/3072).
- [orval#3239](https://github.com/orval-labs/orval/pull/3239) (April 2026) turned validation failures into warnings.
- In 8.49.0, validation in `resolveSpec` is a **hard error again**. The only opt-out is `input.unsafeDisableValidation`, which prints "Bug reports with validation disabled will not be accepted."

There are two clean workarounds, both verified:

1. **Recommended:** an `input.override.transformer` that removes `itemSchema` from response content before validation runs (about 10 lines, see §5).
2. Relabel the document as `openapi: "3.2.0"`. Orval then accepts `itemSchema` as-is. I tested this and it generated fine, but it lies about FastAPI's output, so (1) is preferred.

Native SSE generation is in progress upstream ([orval#4608](https://github.com/orval-labs/orval/issues/4608), PR [#4610](https://github.com/orval-labs/orval/pull/4610), opened 2026-11-26 by maintainer melloware). It targets fetch, returns typed `AsyncIterable`s, and reconnects using `Last-Event-ID`. We should not wait for it.

### Typing SSE payloads today (any generator)

No generator types the event payloads today. Hey API comes closest: it has an SSE client, but the payload is `unknown`.

Do this instead:

1. Make every SSE payload a named Pydantic model, so FastAPI puts it in `components.schemas` and the generator emits its TS type. `TestProgress` showed up this way in every tool's output.
2. Write a small hand-written wrapper, about 20 lines over `EventSource` or `fetch` + a stream reader, with a generic `subscribe<T>(url, onEvent: (e: T) => void)`.
3. Call it with the generated type, e.g. `subscribe<TestProgress>(...)`.
4. If one endpoint sends several event types, model the payload as a discriminated union. Then the `event:` name and the `data` type stay tied together in one generated type.

### Pydantic-side tip

A discriminator `Literal` with a default (`kind: Literal["sprt"] = "sprt"`) becomes optional in the output types. Either declare it without a default, or set `model_config = ConfigDict(json_schema_serialization_defaults_required=True)` on response models. Then response types mark it required, and the narrowing works in every generator.

## 3. Framework coupling

| Tool | Plain fetch | TanStack Query targets | Other |
|---|---|---|---|
| Orval | `client: 'fetch'` (also axios, Angular) | React, Vue, Svelte, Solid, Angular (`client: 'react-query' \| 'vue-query' \| 'svelte-query' \| 'solid-query' \| 'angular-query'`) | SWR, SolidStart, Pinia Colada, Hono, zod, MSW mocks, MCP ([README](https://github.com/orval-labs/orval#readme), `packages/`) |
| Hey API | own fetch/axios/ky/next/nuxt/ofetch clients, vendored into the output | React, Vue, Svelte, Solid, Angular, Preact (`plugins/@tanstack/*`) | Pinia Colada, SWR, zod/valibot/arktype, MSW, oRPC |
| Kubb | via plugins | React, Vue, Svelte, Solid (in `kubb-labs/plugins`) | zod, faker, MSW |
| openapi-typescript | `openapi-fetch` | `openapi-react-query` (React only) | – |
| OpenAPI Generator | fetch classes | none | – |

**This should not weigh on the framework choice.** Orval (and Hey API) produce TanStack Query output for all four candidate frameworks, and the plain-fetch output works with any of them. I suggest generating **plain-fetch functions plus a TanStack Query layer for the chosen framework**. If we later want to drop TanStack Query, the fetch functions stay valid.

## 4. If the chosen tool dies

- **What Orval generates:** a single self-contained `.ts` file (311 lines for the probe). It has types plus thin `fetch` wrappers and has **no runtime dependency** on Orval. The TanStack variant (598 lines) depends only on `@tanstack/*-query`. If Orval died, the code we already generated keeps working and type-checking. We would just stop regenerating.
- **Moving to another tool is cheap**, because Pydantic stays the source of truth and the generated code is disposable:
  - Model type names are essentially the same across Orval, Hey API, Kubb and OAG (`Test`, `TestCreate`, `BatchInput`, `BatchOutput`), so most call sites only see changed import paths.
  - Function names derive from `operationId`. Pinning `operationId`s on the server (a `generate_unique_id_function` that returns the route name, e.g. `get_test` instead of `get_test_api_tests__test_id__get`) keeps them stable across tools. **Do this from day one.**
  - The real switching cost is the TanStack hook signatures (each tool's `useXxx` arguments differ). Keeping a thin app-level `api/` module between components and generated code limits that cost.
- **Options from most to least lock-in:**
  1. OpenAPI Generator: heaviest runtime, 1.9k lines of mappers.
  2. Hey API: vendors a 2k-line client runtime into the output.
  3. Orval or Kubb.
  4. Types only (openapi-typescript or Kubb plugin-ts) with hand-written fetch. This is the fallback if every client generator disappointed us.

## 5. Recommendation and CI wiring

**Recommendation:** Orval 8.x with `client: 'fetch'`, plus the TanStack Query client for the chosen framework, pinned to an exact version. Use the SSE `itemSchema` transformer and type SSE payloads with a hand-written wrapper over generated models. Hey API is the fallback if Orval regresses; its output was the most precise in the probe, but its maintenance has stalled. Do not use openapi-typescript/openapi-fetch.

Sketch of the wiring:

```js
// web/orval.config.cjs
const input = { target: './openapi.json', override: { transformer: './orval/strip-item-schema.cjs' } };
module.exports = {
  api: { input, output: { target: './src/api/generated.ts', client: 'svelte-query' /* or react-query, … */, httpClient: 'fetch', mode: 'single' } },
};

// web/orval/strip-item-schema.cjs — FastAPI emits OAS 3.2 `itemSchema` for SSE/JSONL routes under a 3.1 header.
module.exports = (spec) => {
  for (const item of Object.values(spec.paths ?? {}))
    for (const op of Object.values(item))
      for (const r of Object.values(op?.responses ?? {}))
        for (const m of Object.values(r?.content ?? {}))
          if (m.itemSchema) { delete m.itemSchema; m.schema = { type: 'string' }; }
  return spec;
};
```

The drift check in CI:

1. Dump the schema without starting a server: `python -c "import json; from plyforge.app import app; print(json.dumps(app.openapi(), indent=2, sort_keys=True))" > web/openapi.json`.
2. Run `npx orval --config web/orval.config.cjs`.
3. Run `git diff --exit-code web/openapi.json web/src/api/`. This fails the build if a Pydantic change was not regenerated and committed.
4. Run `tsc --noEmit` on the SPA. This catches call sites broken by a schema change.

Commit both `openapi.json` and the generated client, so reviews show API changes as a diff. Have Renovate bump Orval like any other dependency. The drift check plus `tsc` will catch a bad release.

## Sources

- openapi-typescript maintenance-mode announcement: https://github.com/openapi-ts/openapi-typescript/issues/2874 (2026-09-19); "Is this project still maintained?" https://github.com/openapi-ts/openapi-typescript/issues/2843
- Release and commit data: GitHub API for `openapi-ts/openapi-typescript`, `hey-api/hey-api` (formerly `hey-api/openapi-ts`), `orval-labs/orval`, `kubb-labs/kubb`, `kubb-labs/plugins`, `OpenAPITools/openapi-generator`, `fastapi/fastapi`; npm registry `time` metadata for each package.
- FastAPI SSE OpenAPI emission: `fastapi/openapi/utils.py` (0.165.0, `is_sse_stream` branch), `fastapi/sse.py`; FastAPI releases 0.134.0 (2026-02-27) and 0.135.0 (2026-03-01).
- Orval SSE validation: https://github.com/orval-labs/orval/issues/3072, https://github.com/orval-labs/orval/pull/3239, `resolveSpec` in orval 8.49.0 `dist/config-*.mjs`; native SSE work https://github.com/orval-labs/orval/issues/4608, https://github.com/orval-labs/orval/pull/4610
- Orval supported clients: https://github.com/orval-labs/orval#readme; Hey API plugins: `packages/openapi-ts/src/plugins/` in hey-api/hey-api
- Hands-on probe: FastAPI 0.165.0 / Pydantic 2.14.4 / Python 3.14.4 schema run through orval 8.49.0, @hey-api/openapi-ts 0.99.0, openapi-typescript 7.13.0, kubb 5.28.0 + @kubb/plugin-ts 6.0.2, openapi-generator-cli v7.28.0 (Docker); outputs compiled with `tsc --strict`.
