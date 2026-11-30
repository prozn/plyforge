"""A real worker loop building with its toolchain and reporting its Capabilities.

The worker builds each side with the first compiler the Build profile accepts that it
has, passing it to make as `CC=` and `CXX=`, and records it with the Batch. It probes
its machine again between Batches and says hello again when its Capabilities change.
"""

from typing import TYPE_CHECKING

from conftest import HOST_GCC, PATCH_BENCH
from plyforge_protocol import CpuFlag
from plyforge_worker.capabilities import Machine, ProbeOptions, machine_of
from plyforge_worker.toolchain import FoundTool, Toolchain

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker


def logging_compiler(tmp_path: Path, name: str) -> tuple[str, Path]:
    """A compiler that notes each call in a log, then runs the host's `cc`."""
    log = tmp_path / f"{name}.log"
    script = tmp_path / name
    script.write_text(f'#!/bin/sh\necho "$@" >> {log}\nexec cc "$@"\n')
    script.chmod(0o755)
    return str(script), log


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
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    test_id = await stub_test_with_compilers(
        instance,
        stub_engine,
        [{"compiler": "clang", "min_version": "99"}, {"compiler": "rust"}, {"compiler": "gcc"}],
    )
    token = (await instance.new_worker_token())["token"]
    gcc, gcc_log = logging_compiler(tmp_path, "gcc-15")
    clang, clang_log = logging_compiler(tmp_path, "clang-18")
    toolchain = Toolchain(
        {
            **HOST_GCC.tools,
            "gcc": FoundTool("gcc", "15.2.0", make_vars={"CC": gcc, "CXX": gcc}),
            "clang": FoundTool("clang", "18.1.3", make_vars={"CC": clang, "CXX": clang}),
        }
    )

    machine = machine_of(ProbeOptions(threads=2), toolchain)

    async def probe() -> Machine:
        return machine

    async with start_worker(token, threads=2, probe=probe) as worker:
        assert await worker.work_once() is None  # played a Batch

    assert len(gcc_log.read_text().splitlines()) == 2  # Dev and Base  # noqa: PLR2004
    assert not clang_log.exists()  # too old for the profile
    table = (await instance.client.get(f"/api/v1/tests/{test_id}/workers")).json()
    assert table["workers"][0]["compiler"] == "gcc 15.2.0"


async def test_the_worker_says_hello_again_when_its_capabilities_change(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    await stub_test_with_compilers(instance, stub_engine, [{"compiler": "gcc"}])
    token = (await instance.new_worker_token())["token"]
    without_gcc = Toolchain({k: v for k, v in HOST_GCC.tools.items() if k != "gcc"})
    machines = [
        machine_of(ProbeOptions(threads=2), without_gcc),
        machine_of(ProbeOptions(threads=2), HOST_GCC),
    ]

    async def probe() -> Machine:
        return machines[0] if len(machines) == 1 else machines.pop(0)

    async def unmet() -> list[str]:
        found = await instance.client.get("/api/v1/workers/eligibility", params={"engine": "stub"})
        return [u["requirement"] for u in found.json()["workers"][0]["unmet"]]

    async with start_worker(token, threads=2, probe=probe) as worker:
        worker.reprobe_seconds = 0
        assert await unmet() == ["compiler"]
        assert await worker.work_once() is None  # gcc appeared: it played a Batch

    assert await unmet() == []


async def test_the_worker_skips_a_preferred_compiler_that_doesnt_know_a_flag(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    test_id = await stub_test_with_compilers(
        instance, stub_engine, [{"compiler": "gcc"}, {"compiler": "clang"}], cpu_flags=["avx2"]
    )
    token = (await instance.new_worker_token())["token"]
    gcc, gcc_log = logging_compiler(tmp_path, "gcc-9")
    clang, clang_log = logging_compiler(tmp_path, "clang-18")
    toolchain = Toolchain(
        {
            **HOST_GCC.tools,
            "gcc": FoundTool(
                "gcc", "9.5.0", make_vars={"CC": gcc, "CXX": gcc}, cpu_flags=frozenset()
            ),
            "clang": FoundTool(
                "clang",
                "18.1.3",
                make_vars={"CC": clang, "CXX": clang},
                cpu_flags=frozenset({CpuFlag.AVX2}),
            ),
        }
    )
    machine = machine_of(ProbeOptions(threads=2), toolchain)

    async def probe() -> Machine:
        return machine

    async with start_worker(token, threads=2, probe=probe) as worker:
        assert await worker.work_once() is None  # played a Batch

    assert not gcc_log.exists()
    assert len(clang_log.read_text().splitlines()) == 2  # Dev and Base  # noqa: PLR2004
    table = (await instance.client.get(f"/api/v1/tests/{test_id}/workers")).json()
    assert table["workers"][0]["compiler"] == "clang 18.1.3"
