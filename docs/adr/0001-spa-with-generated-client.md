# React SPA with an Orval-generated client, not server-rendered htmx

The front end is a React SPA (Vite, TanStack Query/Router), served by FastAPI from the same origin with cookie sessions, rather than Jinja + htmx. The public API is in scope anyway, so the UI uses it every day instead of letting it drift, and the live test page, test-creation form and settings editor need a lot of client state. We accepted the SPA only on the condition that the server's Pydantic models stay the single source of truth: an Orval-generated TypeScript client is committed, and CI regenerates it and fails on drift.

## Considered Options

- **Jinja + htmx 2**: no Node toolchain and less code, but the interactive pages would need Alpine or hand-written JS. If a maintained client generator ever stops being available, this is the option we fall back to.
- **openapi-typescript + openapi-fetch**: it went into maintenance mode, with no handover, on 2026-09-19.
- **Hey API**: the most precise types, but it has one maintainer and has stalled at 0.x. It is the documented fallback generator.

## Consequences

- Node is only needed at build time: a multi-stage Dockerfile builds `web/`, and the runtime image is Python only.
- FastAPI writes OpenAPI 3.2 `itemSchema` syntax for SSE routes, so a small Orval transformer strips it. SSE payloads are typed by a hand-written wrapper over the generated models.
- Generated code has no runtime dependency on Orval, so switching generators later is cheap.

Research: [Generating a typed TypeScript client from FastAPI](https://github.com/prozn/plyforge/issues/17); decision: [Choose the tech stack](https://github.com/prozn/plyforge/issues/9).
