# syntax=docker/dockerfile:1

# Node builds the SPA and goes no further: the runtime image is Python only. The SPA is
# the same on every architecture, so a multi-arch build makes it once, natively.
FROM --platform=$BUILDPLATFORM node:26-slim AS web
RUN npm install --global pnpm@12.29.0
WORKDIR /src/web
COPY web/package.json web/pnpm-lock.yaml web/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm build

FROM python:3.14-slim AS python
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock LICENSE ./
COPY protocol/pyproject.toml protocol/
COPY server/pyproject.toml server/
COPY worker/pyproject.toml worker/
RUN uv sync --locked --no-dev --package plyforge --no-install-workspace
COPY protocol/ protocol/
COPY server/ server/
RUN uv sync --locked --no-dev --package plyforge --no-editable

FROM python:3.14-slim
LABEL org.opencontainers.image.source=https://github.com/prozn/plyforge \
    org.opencontainers.image.licenses=GPL-3.0-or-later \
    org.opencontainers.image.title=plyforge \
    org.opencontainers.image.description="A Plyforge instance: the web UI, API and worker orchestrator for testing chess engines."
# git mirrors Engine repos to resolve Revisions. pg_dump and pg_restore back up the
# database and dump it before migrations; they come from the PostgreSQL apt repository,
# since they must be no older than the server, which is the bundled postgres:18.
ADD --chmod=644 https://www.postgresql.org/media/keys/ACCC4CF8.asc /usr/share/keyrings/pgdg.asc
RUN . /etc/os-release \
    && echo "deb [signed-by=/usr/share/keyrings/pgdg.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install --yes --no-install-recommends git ca-certificates postgresql-client-18 \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --system --uid 1000 --home-dir /app plyforge \
    && mkdir /data && chown plyforge /data
COPY --from=python /app/.venv /app/.venv
COPY --from=web /src/web/dist /app/web
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PLYFORGE_WEB_DIR=/app/web
USER plyforge
VOLUME /data
EXPOSE 8000
CMD ["plyforge", "serve"]
