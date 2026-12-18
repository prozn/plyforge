# syntax=docker/dockerfile:1

# The optional worker image, for Linux hosts: a worker with a ready-made toolchain.
# `just worker-image` builds it as ghcr.io/prozn/plyforge-worker:dev. Run it with its
# config and caches in a volume:
#
#     docker run -d --name plyforge-worker -v plyforge-worker:/data \
#         ghcr.io/prozn/plyforge-worker:dev --url https://plyforge.example --token plfw_...
#
# Containers share the host's kernel, so engines built here with -march=native or
# target-cpu=native suit the host's CPU. Nothing in the image itself is built with
# native flags, so it runs on any CPU of its architecture. Under Docker Desktop on
# macOS or Windows the games run in a Linux VM instead: run the worker natively there.
#
# Auto-update is off by default (PLYFORGE_NO_AUTO_UPDATE=1): update the worker by
# rebuilding the image at the instance's version. To have it relaunch itself through
# uvx inside the container instead, run it with `-e PLYFORGE_NO_AUTO_UPDATE=0`: the
# variable wins over the saved config on every start, so a one-off `--auto-update`
# wouldn't last.

ARG UBUNTU=ubuntu:26.04

FROM ${UBUNTU} AS python
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_INSTALL_DIR=/opt/python
RUN uv python install 3.14
WORKDIR /app
COPY pyproject.toml uv.lock LICENSE ./
COPY protocol/pyproject.toml protocol/
COPY server/pyproject.toml server/
COPY worker/pyproject.toml worker/
RUN uv sync --locked --no-dev --package plyforge-worker --no-install-workspace
COPY protocol/ protocol/
COPY worker/ worker/
RUN uv sync --locked --no-dev --package plyforge-worker --no-editable

FROM ${UBUNTU}
LABEL org.opencontainers.image.source=https://github.com/prozn/plyforge \
    org.opencontainers.image.licenses=GPL-3.0-or-later \
    org.opencontainers.image.title=plyforge-worker \
    org.opencontainers.image.description="A Plyforge worker with gcc, clang and Rust, for Linux hosts."
# gcc and clang, with llvm-profdata and the compiler runtimes clang's PGO builds need,
# make and git to build engines, and curl for rustup.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        build-essential clang llvm lld libclang-dev libclang-rt-dev make git \
        ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
# The worker runs as plyforge, which owns the Rust toolchain so cargo can fetch crates.
RUN useradd --create-home --uid 1001 plyforge \
    && mkdir /data /opt/rustup /opt/cargo \
    && chown plyforge /data /opt/rustup /opt/cargo
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/
COPY --from=python /opt/python /opt/python
COPY --from=python /app/.venv /app/.venv
ENV RUSTUP_HOME=/opt/rustup \
    CARGO_HOME=/opt/cargo \
    PATH=/app/.venv/bin:/opt/cargo/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_INSTALL_DIR=/opt/python \
    PLYFORGE_WORKER_HOME=/data \
    PLYFORGE_NO_AUTO_UPDATE=1
USER plyforge
# A minimal stable Rust; no RUSTFLAGS, so nothing in the image is CPU-specific.
RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs \
        | sh -s -- -y --no-modify-path --profile minimal --default-toolchain stable
VOLUME /data
ENTRYPOINT ["plyforge-worker"]
