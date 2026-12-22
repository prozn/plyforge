"""A real worker loop building with its toolchain and reporting its Capabilities.

The worker builds each side with the first compiler the Build profile accepts that it
has, passing it to make as `CC=` and `CXX=`, and records it with the Batch. It probes
its machine again once no Lane plays and says hello again when its Capabilities change.

The probe's commands are answered from recorded output (`fake_toolchain`); the
compilers make runs are small scripts on PATH that note each call and run the host's
`cc`.
"""

import os
from typing import TYPE_CHECKING

import pytest
from fake_toolchain import (
    BASICS,
    CLANG_DUMP,
    GCC_DUMP,
    FakeTools,
    c_compiler,
    llvm_profdata,
    without_macro,
)

from conftest import PATCH_BENCH

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker


# A compiler builds Dev's engine and Base's, one call each.
BOTH_SIDES = 2


class Compilers:
    """Logging compiler scripts in a directory put first on PATH."""

    def __init__(self, directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.directory = directory
        directory.mkdir()
        monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")

    def add(self, *names: str) -> None:
        for name in names:
            script = self.directory / name
            script.write_text(f'#!/bin/sh\necho "$@" >> {self.log(name)}\nexec cc "$@"\n')
            script.chmod(0o755)

    def log(self, name: str) -> Path:
        return self.directory / f"{name}.log"

    def calls(self, name: str) -> int:
        log = self.log(name)
        return len(log.read_text().splitlines()) if log.exists() else 0


@pytest.fixture
def shared_builds(tmp_path: Path) -> Path:
    """These tests count compiler runs, so each test's worker builds for itself."""
    builds = tmp_path / "own-builds"
    builds.mkdir()
    return builds


@pytest.fixture
def compilers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Compilers:
    found = Compilers(tmp_path / "bin", monkeypatch)
    found.add("gcc", "g++", "clang", "clang++")
    return found


async def stub_test_with_compilers(
    instance: Instance,
    stub_engine: StubEngineRepo,
    compilers: list[dict[str, object]],
    cpu_flags: list[str] | None = None,
) -> int:
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="Faster search", branch="patch")
    response = await instance.client.post(
        "/api/v1/engines",
        json={
            "name": "Stub",
            "repo_url": stub_engine.url,
            "build_dir": "src",
            "compilers": compilers,
            "cpu_flags": cpu_flags or [],
        },
    )
    assert response.is_success, response.text
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=12)
    return test["id"]


async def test_the_worker_builds_with_the_first_accepted_compiler_it_has(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    compilers: Compilers,
) -> None:
    test_id = await stub_test_with_compilers(
        instance,
        stub_engine,
        [{"compiler": "clang", "min_version": "99"}, {"compiler": "rust"}, {"compiler": "gcc"}],
    )
    token = (await instance.new_worker_token())["token"]
    tools = FakeTools(
        {
            **BASICS,
            **c_compiler("gcc", "g++", GCC_DUMP),
            **c_compiler("clang", "clang++", CLANG_DUMP),
            **llvm_profdata("22.1.8"),
        }
    )

    async with start_worker(token, threads=2, tools=tools) as worker:
        assert await worker.work_once() is None  # played a Batch

    assert compilers.calls("gcc") == BOTH_SIDES
    assert compilers.calls("clang") == 0  # 22 is too old for the profile
    table = (await instance.client.get(f"/api/v1/tests/{test_id}/workers")).json()
    assert table["workers"][0]["compiler"] == "gcc 15.2.0"


async def test_the_worker_skips_a_preferred_compiler_that_doesnt_know_a_flag(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    compilers: Compilers,
) -> None:
    test_id = await stub_test_with_compilers(
        instance, stub_engine, [{"compiler": "gcc"}, {"compiler": "clang"}], cpu_flags=["avx2"]
    )
    token = (await instance.new_worker_token())["token"]
    tools = FakeTools(
        {
            **BASICS,
            **c_compiler("gcc", "g++", without_macro(GCC_DUMP, "__AVX2__")),
            **c_compiler("clang", "clang++", CLANG_DUMP),
            **llvm_profdata("22.1.8"),
        }
    )

    async with start_worker(token, threads=2, tools=tools) as worker:
        assert await worker.work_once() is None  # played a Batch

    assert compilers.calls("gcc") == 0
    assert compilers.calls("clang") == BOTH_SIDES
    table = (await instance.client.get(f"/api/v1/tests/{test_id}/workers")).json()
    assert table["workers"][0]["compiler"] == "clang 22.1.8"


async def test_the_worker_says_hello_again_when_its_capabilities_change(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    compilers: Compilers,
) -> None:
    await stub_test_with_compilers(instance, stub_engine, [{"compiler": "gcc"}])
    token = (await instance.new_worker_token())["token"]
    tools = FakeTools(dict(BASICS))  # no compiler yet

    async def unmet() -> list[str]:
        found = await instance.client.get("/api/v1/workers/eligibility", params={"engine": "stub"})
        return [u["requirement"] for u in found.json()["workers"][0]["unmet"]]

    async with start_worker(token, threads=2, tools=tools) as worker:
        assert await unmet() == ["compiler"]
        tools.outputs.update(c_compiler("gcc", "g++", GCC_DUMP))  # gcc is installed
        worker.reprobe_seconds = 0  # probe again before the next Batch
        assert await worker.work_once() is None  # it said hello again and played

    assert await unmet() == []
    assert compilers.calls("gcc") == BOTH_SIDES
