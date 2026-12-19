# Every task in the repo runs through this file. `just` comes from the
# rust-just dev dependency: run `uv run just <recipe>` or activate the venv.

set shell := ["bash", "-euo", "pipefail", "-c"]

image := "ghcr.io/prozn/plyforge:dev"
worker_image := "ghcr.io/prozn/plyforge-worker:dev"
release_image := "ghcr.io/prozn/plyforge"
release_worker_image := "ghcr.io/prozn/plyforge-worker"

# List the recipes.
default:
    @just --list

# Install Python and web dependencies.
setup:
    uv sync --locked
    pnpm -C web install --frozen-lockfile

# The fast checks: no database or Docker needed.
lint: lint-python lint-web api-check version-check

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

# Server scenario tests (needs Docker for Postgres). `test-worker` runs the worker's.
test *args:
    uv run pytest server/tests {{ args }}

# Run server tests in up to four processes, each with its own Postgres container.
test-parallel *args:
    uv run pytest server/tests -n auto --maxprocesses=4 --dist worksteal {{ args }}

# Fail when the ORM models and the migrations disagree (needs Docker).
alembic-check:
    uv run python tools/alembic_scratch.py check

# Write a migration from the model changes (needs Docker).
migration message:
    uv run python tools/alembic_scratch.py revision --autogenerate -m "{{ message }}"

# The worker's tests, including those that run this machine's real tools.
test-worker *args:
    uv run pytest worker/tests -m "native or not native" {{ args }}

test-web:
    pnpm -C web exec vitest run

# Build the instance image.
image:
    docker build -t {{ image }} .

# Build the optional Linux worker image, with its toolchain.
worker-image:
    docker build -f worker/Dockerfile -t {{ worker_image }} .

# Build the release's amd64 and arm64 images for `version`; `--push` publishes them.
release-images version *args:
    #!/usr/bin/env bash
    set -euo pipefail
    # X.Y.Z, and X.Y and X unless a newer release holds them; the worker image X.Y.Z only.
    tags=()
    for tag in $(uv run python tools/release_version.py tags {{ version }}); do
        tags+=(-t "{{ release_image }}:$tag")
    done
    build=(docker buildx build --platform linux/amd64,linux/arm64
        --label org.opencontainers.image.version={{ version }} {{ args }})
    "${build[@]}" "${tags[@]}" .
    "${build[@]}" -f worker/Dockerfile -t {{ release_worker_image }}:{{ version }} .

# Build the protocol and worker packages that PyPI gets, into dist/protocol and dist/worker.
dist:
    rm -rf dist
    uv build --package plyforge-protocol --out-dir dist/protocol
    uv build --package plyforge-worker --out-dir dist/worker

# Check the shared version against the tag (vX.Y.Z), or with no tag for consistency.
version-check *tag:
    uv run python tools/release_version.py check {{ tag }}

# Set the shared version to `version` (X.Y.Z) for a release. The API schema and
# client carry it, so they are regenerated too.
bump version:
    uv run python tools/release_version.py bump {{ version }}
    uv lock
    uv sync --quiet
    just generate

# The tests of the release tooling in tools/.
test-tools:
    uv run pytest tools/tests

# Playwright against the built image, run under compose on a spare port.
[positional-arguments]
e2e *args: image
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
        pnpm -C web exec playwright test "$@"

# Real games of a real engine through this worker against the image (Docker, network, rustup).
smoke: image
    #!/usr/bin/env bash
    set -euo pipefail
    export PLYFORGE_VERSION=dev PLYFORGE_PORT=18081 PLYFORGE_URL=http://localhost:18081
    compose=(docker compose -p plyforge-smoke -f compose.yml)
    trap '"${compose[@]}" down -v --remove-orphans >/dev/null 2>&1' EXIT
    "${compose[@]}" up -d --wait
    link="$("${compose[@]}" logs app | grep -o 'http[^ ]*/setup?token=[^ ]*' | tail -n 1)"
    uv run python tools/smoke.py "$PLYFORGE_URL" "$link"

# Upgrade an instance seeded on release `from`'s image (such as 1.2.0) to the built image.
upgrade-test from: image
    #!/usr/bin/env bash
    set -euo pipefail
    export PLYFORGE_PORT=18082 PLYFORGE_URL=http://localhost:18082
    export PLYFORGE_E2E_REPOS="$(mktemp -d)"
    state="$(mktemp)"
    uv run python tools/stub_engine.py "$PLYFORGE_E2E_REPOS/stub-engine.git"
    printf '[safe]\n\tdirectory = *\n' > "$PLYFORGE_E2E_REPOS/gitconfig"
    chmod -R a+rX "$PLYFORGE_E2E_REPOS"
    compose=(docker compose -p plyforge-upgrade -f compose.yml -f web/e2e/compose.e2e.yml)
    trap '"${compose[@]}" down -v --remove-orphans >/dev/null 2>&1; rm -rf "$PLYFORGE_E2E_REPOS" "$state"' EXIT
    PLYFORGE_VERSION={{ from }} "${compose[@]}" up -d --wait
    link="$("${compose[@]}" logs app | grep -o 'http[^ ]*/setup?token=[^ ]*' | tail -n 1)"
    uv run python tools/upgrade_check.py seed "$PLYFORGE_URL" "$link" \
        file:///e2e-repos/stub-engine.git "$state"
    PLYFORGE_VERSION=dev "${compose[@]}" up -d --wait
    uv run python tools/upgrade_check.py verify "$PLYFORGE_URL" "$state"

# Run all checks (needs Docker). Lint regenerates the API client before the build.
ci: lint _ci-tests

[parallel]
_ci-tests: test-parallel _ci-other

_ci-other: test-tools test-worker alembic-check test-web e2e

# A local instance for manual testing. Its state lives in `.dev/` and the
# `plyforge-dev-db` container; `just dev-reset` removes both.
dev_db := "plyforge-dev-db"
dev_db_port := "55432"
dev_env := "PLYFORGE_DATABASE_URL=postgresql://plyforge:plyforge@localhost:" + dev_db_port + "/plyforge PLYFORGE_DATA_DIR=.dev/data PLYFORGE_PG_BIN_DIR=.dev/pg-tools PLYFORGE_ALLOW_FILE_REPOS=true"

# Start the dev Postgres, creating it on the first run (needs Docker).
dev-db:
    docker start {{ dev_db }} >/dev/null 2>&1 || docker run --detach --name {{ dev_db }} \
        --env POSTGRES_USER=plyforge --env POSTGRES_PASSWORD=plyforge --env POSTGRES_DB=plyforge \
        --publish 127.0.0.1:{{ dev_db_port }}:5432 --volume {{ dev_db }}:/var/lib/postgresql \
        postgres:18 >/dev/null
    uv run python tools/pg_in_container.py {{ dev_db }} install .dev/pg-tools

# Build the SPA and run the instance on http://localhost:8000.
serve: dev-db
    pnpm -C web run build
    mkdir -p .dev/data
    {{ dev_env }} PLYFORGE_URL=http://localhost:8000 PLYFORGE_WEB_DIR=web/dist uv run plyforge serve

# Run the API on :8000 for `just web-dev`; links the instance prints point at Vite.
serve-api: dev-db
    mkdir -p .dev/data
    {{ dev_env }} PLYFORGE_URL=http://localhost:5173 uv run plyforge serve

# Vite with hot reload on http://localhost:5173, proxying to `just serve-api`.
web-dev:
    pnpm -C web run dev

# Run a worker against the dev instance. The first run needs `--token plfw_...`.
worker *args:
    PLYFORGE_WORKER_HOME=.dev/worker uv run plyforge-worker --url http://localhost:8000 {{ args }}

# Run a `plyforge` command against the dev instance with `just serve` stopped, such as
# `just plyforge backup > dev.tar`, `just plyforge restore < dev.tar` or `just plyforge access report`.
plyforge *args: dev-db
    @{{ dev_env }} PLYFORGE_URL=http://localhost:8000 uv run plyforge {{ args }}

# Delete the dev instance's database, mirrors and worker config.
dev-reset:
    docker rm --force --volumes {{ dev_db }} >/dev/null 2>&1 || true
    docker volume rm {{ dev_db }} >/dev/null 2>&1 || true
    rm -rf .dev

# Record this machine's compiler outputs for the toolchain probe tests; name C compilers
# to record those instead of gcc, clang and rustc.
record-toolchain *compilers:
    uv run python tools/record_toolchain.py {{ compilers }}

# Record this machine's CPU topology for the topology probe tests, as `NAME`.
record-topology name:
    uv run python tools/record_topology.py {{ name }}
