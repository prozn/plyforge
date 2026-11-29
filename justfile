# Every task in the repo runs through this file. `just` comes from the
# rust-just dev dependency: run `uv run just <recipe>` or activate the venv.

set shell := ["bash", "-euo", "pipefail", "-c"]

image := "ghcr.io/prozn/plyforge:dev"

# List the recipes.
default:
    @just --list

# Install Python and web dependencies.
setup:
    uv sync --locked
    pnpm -C web install --frozen-lockfile

# The fast checks GitHub runs: no database or Docker needed.
lint: lint-python lint-web api-check

lint-python:
    uv run ruff format --check
    uv run ruff check
    uv run ty check

lint-web:
    pnpm -C web exec biome ci .
    pnpm -C web exec tsc --noEmit

# Regenerate the API schema and client, then fail if they differ from git.
api-check: generate
    git diff --exit-code -- web/openapi.json web/src/api/generated
    @untracked="$(git ls-files --others --exclude-standard -- web/openapi.json web/src/api/generated)"; \
        if [ -n "$untracked" ]; then echo "Generated files not in git: $untracked"; exit 1; fi

# Regenerate web/openapi.json and the Orval client from the server's models.
generate:
    uv run plyforge openapi > web/openapi.json
    pnpm -C web run --silent generate

# Apply the formatters and safe lint fixes.
fix:
    uv run ruff format
    uv run ruff check --fix
    pnpm -C web exec biome check --write .

# Server scenario tests (needs Docker for Postgres).
test *args:
    uv run pytest {{ args }}

# Fail when the ORM models and the migrations disagree (needs Docker).
alembic-check:
    uv run python tools/alembic_scratch.py check

# Write a migration from the model changes (needs Docker).
migration message:
    uv run python tools/alembic_scratch.py revision --autogenerate -m "{{ message }}"

test-web:
    pnpm -C web exec vitest run

# Build the instance image.
image:
    docker build -t {{ image }} .

# Playwright against the built image, run under compose on a spare port.
e2e: image
    #!/usr/bin/env bash
    set -euo pipefail
    export PLYFORGE_VERSION=dev PLYFORGE_PORT=18080 PLYFORGE_URL=http://localhost:18080
    export PLYFORGE_E2E_REPOS="$(mktemp -d)"
    uv run python tools/stub_engine.py "$PLYFORGE_E2E_REPOS/stub-engine.git"
    printf '[safe]\n\tdirectory = *\n' > "$PLYFORGE_E2E_REPOS/gitconfig"
    chmod -R a+rX "$PLYFORGE_E2E_REPOS"
    compose=(docker compose -p plyforge-e2e -f compose.yml -f web/e2e/compose.e2e.yml)
    trap '"${compose[@]}" down -v --remove-orphans >/dev/null 2>&1; rm -rf "$PLYFORGE_E2E_REPOS"' EXIT
    "${compose[@]}" up -d --wait
    link="$("${compose[@]}" logs app | grep -o 'http[^ ]*/setup?token=[^ ]*' | tail -n 1)"
    pnpm -C web exec playwright install chromium
    PLYFORGE_E2E_URL="$PLYFORGE_URL" PLYFORGE_E2E_SETUP_LINK="$link" \
        PLYFORGE_E2E_REPO_URL=file:///e2e-repos/stub-engine.git \
        pnpm -C web exec playwright test

# Everything, as the release gate will run it. Needs Docker.
ci: lint test alembic-check test-web e2e

# Rewrite the golden values in server/tests/data by running Fishtest's own stats code.
stats-golden:
    uv run --isolated --no-project --python 3.14 --with scipy==1.16.3 --with markupsafe==3.0.3 python tools/fishtest_golden.py
