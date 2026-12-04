# plyforge

A modern take on OpenBench: a lightweight web UI and orchestrator that distributes engine-testing work to worker instances.

## Coding standards

The layout, recipes and coding standards are in [`CONTRIBUTING.md`](CONTRIBUTING.md). Run `uv run just lint` before you finish, and `uv run just ci` when the change touches behaviour.

Before adding or changing a test, read "Tests" in `CONTRIBUTING.md`, especially "Keeping tests fast and deterministic".

## Research

Background on OpenBench, SPRT/Elo maths, SPSA, fastchess, workers and the stack is in `docs/research/<topic>.md`. Where research and an ADR in `docs/adr/` disagree, the ADR wins.

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues on `prozn/plyforge`, managed with the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Uses the five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root, created only when needed. See `docs/agents/domain.md`.

## Lint and type findings

- Fix the cause of a lint or type finding: narrow, validate or retype the value. A cast or escape hatch hides the finding instead: in TypeScript `as` (`as const` and `satisfies` are fine), a non-null `!`, `any` or `@ts-ignore`; in Python `cast()`, `Any` or a bare `# type: ignore`.
- Keep the checker config as it is on `main`: the ruff and ty sections of `pyproject.toml`, `tsconfig.json` and `biome.json`. If a rule looks wrong for this codebase, stop and say so. Any change to that config, additions included, goes in the PR description with its reason.
- Suppress only as a last resort: one line, one named rule and a reason, such as `# noqa: S603  # args come from the probe table`, `# ty: ignore[invalid-argument-type]  # <reason>`, `// biome-ignore lint/style/noNonNullAssertion: <reason>` or `// @ts-expect-error <reason>`.
