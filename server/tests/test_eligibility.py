"""Which workers may play a test.

A worker is offered a test only if both sides' Build profiles accept a compiler it has,
it has their CPU flags and operating system, it has the threads one game needs and the
Syzygy tables the test needs. The test form counts the active workers that qualify and
says, for each one that doesn't, which requirement it fails.
"""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

from stub_engine import DEFAULT_BENCH

from conftest import CPU_FLAGS, PATCH_BENCH, TOOLS, draft, hello, raw_worker

if TYPE_CHECKING:
    from collections.abc import Mapping

    from stub_engine import StubEngineRepo

    from conftest import Instance

GCC_ONLY = TOOLS
WITH_CLANG = {**TOOLS, "clang": "18.1.3"}


async def engine_and_test(
    instance: Instance,
    stub_engine: StubEngineRepo,
    engine: Mapping[str, object] | None = None,
    **test: object,
) -> str:
    """Register the stub engine with `engine` settings and create a test of `patch`
    against `main` with `test` settings; returns a worker token."""
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="Faster search", branch="patch")
    response = await instance.client.post(
        "/api/v1/engines",
        json={"name": "Stub", "repo_url": stub_engine.url, "build_dir": "src", **(engine or {})},
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    response = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {
                "engine": "stub",
                "dev_ref": "patch",
                "base_ref": "main",
                "tc": "10+0.1",
                "games": 200,
                **test,
            }
        ),
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    return (await instance.new_worker_token())["token"]


async def test_a_worker_without_an_accepted_compiler_gets_no_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    clang_15 = {"compilers": [{"compiler": "clang", "min_version": "15"}]}
    token = await engine_and_test(instance, stub_engine, clang_15)

    async with (
        raw_worker(instance, token, 2, hello_body=hello(2, tools=GCC_ONLY)) as gcc,
        raw_worker(
            instance, token, 2, hello_body=hello(2, tools={**TOOLS, "clang": "14.0.6"})
        ) as old_clang,
        raw_worker(instance, token, 2, hello_body=hello(2, tools=WITH_CLANG)) as clang,
    ):
        assert await gcc.request_batch(bench=False) is None
        assert await old_clang.request_batch(bench=False) is None
        batch = await clang.request_batch(bench=False)

    assert batch is not None
    assert batch["dev"]["compilers"] == [{"compiler": "clang", "min_version": "15"}]


async def test_profiles_accept_gcc_and_clang_by_default(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await engine_and_test(instance, stub_engine)

    async with raw_worker(instance, token, 2) as worker:
        batch = await worker.request_batch(bench=False)

    assert batch is not None
    assert batch["base"]["compilers"] == [
        {"compiler": "gcc", "min_version": None},
        {"compiler": "clang", "min_version": None},
    ]


async def test_a_worker_needs_make_and_git_to_build(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await engine_and_test(instance, stub_engine)
    no_make = {"git": "2.53.0", "gcc": "15.2.0"}

    async with raw_worker(instance, token, 2, hello_body=hello(2, tools=no_make)) as worker:
        assert await worker.request_batch(bench=False) is None


async def test_a_worker_needs_the_profiles_cpu_flags_and_os(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    profile = {"cpu_flags": ["avx2", "bmi2"], "oses": ["linux", "windows"]}
    token = await engine_and_test(instance, stub_engine, profile)

    async with (
        raw_worker(instance, token, 2, hello_body=hello(2, cpu_flags={"gcc": ["avx2"]})) as no_bmi2,
        raw_worker(instance, token, 2, hello_body=hello(2, os="macos")) as mac,
        raw_worker(instance, token, 2) as linux,
    ):
        assert await no_bmi2.request_batch(bench=False) is None
        assert await mac.request_batch(bench=False) is None
        assert await linux.request_batch(bench=False) is not None


async def test_a_worker_needs_the_threads_of_one_game(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await engine_and_test(instance, stub_engine, dev_threads=4, base_threads=2)

    async with (
        raw_worker(instance, token, 2) as small,
        raw_worker(instance, token, 9, hello_body=hello(9)) as big,
    ):
        assert await small.request_batch(bench=False) is None
        batch = await big.request_batch(bench=False)

    assert batch is not None
    # Nine threads hold two four-thread games; the ninth stays idle.
    assert (batch["concurrency"], batch["dev_threads"], batch["base_threads"]) == (2, 4, 2)


async def test_a_worker_needs_the_syzygy_tables_the_test_needs(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await engine_and_test(instance, stub_engine, syzygy=6)

    async with (
        raw_worker(instance, token, 2) as no_tables,
        raw_worker(instance, token, 2, hello_body=hello(2, syzygy=5)) as five,
        raw_worker(instance, token, 2, hello_body=hello(2, syzygy=7)) as seven,
    ):
        assert await no_tables.request_batch(bench=False) is None
        assert await five.request_batch(bench=False) is None
        batch = await seven.request_batch(bench=False)

    assert batch is not None
    assert batch["syzygy"] == 6  # noqa: PLR2004  # the test's requirement


async def test_a_worker_builds_with_an_accepted_compiler_that_sees_the_flags(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """An older compiler may not know a flag the CPU has: the worker qualifies only if
    some accepted compiler sees every required flag, and builds with that one."""
    profile = {
        "compilers": [{"compiler": "gcc"}, {"compiler": "clang"}],
        "cpu_flags": ["avx512vnni"],
    }
    token = await engine_and_test(instance, stub_engine, profile)
    old_gcc_only = {"gcc": CPU_FLAGS}
    clang_sees_it = {"gcc": CPU_FLAGS, "clang": [*CPU_FLAGS, "avx512vnni"]}

    async with (
        raw_worker(
            instance, token, 2, hello_body=hello(2, tools=WITH_CLANG, cpu_flags=old_gcc_only)
        ) as without,
        raw_worker(
            instance, token, 2, hello_body=hello(2, tools=WITH_CLANG, cpu_flags=clang_sees_it)
        ) as with_clang,
    ):
        assert await without.request_batch(bench=False) is None
        batch = await with_clang.request_batch(bench=False)

    assert batch is not None
    assert batch["dev"]["cpu_flags"] == ["avx512vnni"]


async def test_the_form_says_whether_the_cpu_or_the_compiler_lacks_a_flag(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    profile = {"compilers": [{"compiler": "gcc"}], "cpu_flags": ["avx512vnni"]}
    token = await engine_and_test(instance, stub_engine, profile)
    clang_sees_it = {"gcc": CPU_FLAGS, "clang": [*CPU_FLAGS, "avx512vnni"]}

    async with (
        raw_worker(instance, token, 2, hello_body=hello(2, name="cpu", tools=WITH_CLANG)),
        raw_worker(
            instance,
            token,
            2,
            hello_body=hello(2, name="old-gcc", tools=WITH_CLANG, cpu_flags=clang_sees_it),
        ),
    ):
        response = await instance.client.get(
            "/api/v1/workers/eligibility", params={"engine": "stub"}
        )

    unmet = {w["name"]: [u["detail"] for u in w["unmet"]] for w in response.json()["workers"]}
    assert unmet == {
        "cpu": ["Lacks the CPU flag avx512vnni."],
        "old-gcc": ["gcc 15.2.0 doesn't know the CPU flag avx512vnni."],
    }


async def test_the_form_counts_active_workers_that_qualify_and_says_why_others_dont(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    profile = {"compilers": [{"compiler": "clang", "min_version": "15"}], "cpu_flags": ["avx2"]}
    token = await engine_and_test(instance, stub_engine, profile)
    async with raw_worker(instance, token, 2, hello_body=hello(2, name="gone", tools=WITH_CLANG)):
        pass
    instance.clock.advance(timedelta(minutes=10))  # gone is no longer active

    async with (
        raw_worker(instance, token, 2, hello_body=hello(2, name="ok", tools=WITH_CLANG)),
        raw_worker(
            instance,
            token,
            2,
            hello_body=hello(2, name="gcc", cpu_flags={"gcc": ["sse2"]}, tools=TOOLS),
        ),
        raw_worker(instance, token, 2, hello_body=hello(2, name="tiny", tools=WITH_CLANG)),
    ):
        response = await instance.client.get(
            "/api/v1/workers/eligibility", params={"engine": "stub", "dev_threads": 2}
        )
        none = await instance.client.get(
            "/api/v1/workers/eligibility", params={"engine": "stub", "syzygy": 7}
        )

    assert response.status_code == HTTPStatus.OK, response.text
    found = response.json()
    assert (found["active"], found["qualifying"]) == (3, 2)
    unmet = {w["name"]: [u["requirement"] for u in w["unmet"]] for w in found["workers"]}
    assert unmet == {"ok": [], "tiny": [], "gcc": ["compiler", "cpu_flags"]}
    gcc = next(w for w in found["workers"] if w["name"] == "gcc")
    assert [u["detail"] for u in gcc["unmet"]] == [
        "Has no clang 15 or newer; it has gcc 15.2.0.",
        "Lacks the CPU flag avx2.",
    ]
    assert none.json()["qualifying"] == 0
    assert all("syzygy" in [u["requirement"] for u in w["unmet"]] for w in none.json()["workers"])


async def test_the_form_says_which_workers_are_pinned_to_other_engines(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await engine_and_test(instance, stub_engine)
    await instance.register_engine(stub_engine.url, name="Other")
    pinned_id = uuid.uuid4()

    async with (
        raw_worker(instance, token, 2, pinned_id, hello_body=hello(2, name="pinned")),
        raw_worker(instance, token, 2, hello_body=hello(2, name="free")),
    ):
        response = await instance.client.put(
            f"/api/v1/workers/{pinned_id}/pins", json={"engines": ["other"]}
        )
        assert response.status_code == HTTPStatus.OK, response.text
        stub = await instance.client.get("/api/v1/workers/eligibility", params={"engine": "stub"})
        other = await instance.client.get("/api/v1/workers/eligibility", params={"engine": "other"})

    unmet = {w["name"]: [u["detail"] for u in w["unmet"]] for w in stub.json()["workers"]}
    assert unmet == {"free": [], "pinned": ["Pinned to other."]}
    assert [w["unmet"] for w in other.json()["workers"]] == [[], []]


async def test_the_compiler_each_side_was_built_with_is_recorded(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await engine_and_test(instance, stub_engine)
    async with raw_worker(instance, token, 1, hello_body=hello(1)) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        response = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={
                "dev": {"nodes": [PATCH_BENCH], "nps": [1e6]},
                "base": {"nodes": [DEFAULT_BENCH], "nps": [1e6]},
                "dev_compiler": {"compiler": "gcc", "version": "15.2.0"},
                "base_compiler": {"compiler": "gcc", "version": "15.2.0"},
            },
        )
        assert response.status_code == HTTPStatus.OK, response.text

    table = (await instance.client.get(f"/api/v1/tests/{batch['test_id']}/workers")).json()
    assert table["workers"][0]["compiler"] == "gcc 15.2.0"


async def test_a_failed_build_records_both_sides_compilers(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Dev built before Base failed: both compilers are recorded with the Batch."""
    token = await engine_and_test(instance, stub_engine)
    async with raw_worker(instance, token, 1, hello_body=hello(1)) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        response = await worker.client.post(
            f"/worker/batch/{batch['id']}/failure",
            json={
                "failed": "base",
                "dev_compiler": {"compiler": "gcc", "version": "15.2.0"},
                "base_compiler": {"compiler": "clang", "version": "18.1.3"},
                "error": "make -j exited with 2",
                "log": "engine.c:1: error",
            },
        )
        assert response.status_code == HTTPStatus.OK, response.text

    table = (await instance.client.get(f"/api/v1/tests/{batch['test_id']}/workers")).json()
    assert table["workers"][0]["compiler"] == "Dev gcc 15.2.0, Base clang 18.1.3"


async def test_a_failed_bench_records_the_compilers_it_built_with(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await engine_and_test(instance, stub_engine)
    async with raw_worker(instance, token, 1, hello_body=hello(1)) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        response = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={
                "failed": "dev",
                "error": "stub-1234 bench exited with 1",
                "dev_compiler": {"compiler": "gcc", "version": "15.2.0"},
                "base_compiler": {"compiler": "gcc", "version": "15.2.0"},
            },
        )
        assert response.status_code == HTTPStatus.OK, response.text

    table = (await instance.client.get(f"/api/v1/tests/{batch['test_id']}/workers")).json()
    assert table["workers"][0]["compiler"] == "gcc 15.2.0"


async def test_the_form_counts_workers_against_the_chosen_build_profiles(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await engine_and_test(instance, stub_engine)
    response = await instance.client.post(
        "/api/v1/engines/stub/profiles", json={"name": "mac", "oses": ["macos"]}
    )
    assert response.status_code == HTTPStatus.CREATED, response.text

    async with raw_worker(instance, token, 2):
        default = await instance.client.get(
            "/api/v1/workers/eligibility", params={"engine": "stub"}
        )
        mac = await instance.client.get(
            "/api/v1/workers/eligibility", params={"engine": "stub", "base_profile": "mac"}
        )

    assert default.json()["qualifying"] == 1
    assert mac.json()["qualifying"] == 0
    assert [u["requirement"] for u in mac.json()["workers"][0]["unmet"]] == ["os"]


async def test_the_form_counts_workers_against_each_sides_engine(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await engine_and_test(instance, stub_engine)
    await instance.register_engine(stub_engine.url, name="Other")
    pinned_id = uuid.uuid4()

    async with raw_worker(instance, token, 2, pinned_id, hello_body=hello(2, name="pinned")):
        response = await instance.client.put(
            f"/api/v1/workers/{pinned_id}/pins", json={"engines": ["stub"]}
        )
        assert response.status_code == HTTPStatus.OK, response.text
        mixed = await instance.client.get(
            "/api/v1/workers/eligibility", params={"engine": "stub", "base_engine": "other"}
        )

    assert mixed.status_code == HTTPStatus.OK, mixed.text
    assert [u["detail"] for u in mixed.json()["workers"][0]["unmet"]] == ["Pinned to stub."]


async def test_hash_limits_games_and_explains_why_a_worker_cannot_play(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await engine_and_test(instance, stub_engine, dev_hash=256, base_hash=128)
    threads = 8
    async with (
        raw_worker(
            instance, token, threads, hello_body=hello(threads, name="small", ram_mb=400)
        ) as small,
        raw_worker(
            instance, token, threads, hello_body=hello(threads, name="enough", ram_mb=1024)
        ) as enough,
        raw_worker(instance, token, threads, hello_body=hello(threads, name="unknown")) as unknown,
    ):
        response = await instance.client.get(
            "/api/v1/workers/eligibility",
            params={"engine": "stub", "dev_hash": 256, "base_hash": 128},
        )
        assert response.status_code == HTTPStatus.OK, response.text
        result = response.json()
        assert (result["active"], result["qualifying"]) == (3, 2)
        failed = next(worker for worker in result["workers"] if worker["name"] == "small")
        assert [reason["requirement"] for reason in failed["unmet"]] == ["memory"]
        assert "memory" in failed["unmet"][0]["detail"]
        assert await small.request_batch(bench=False) is None
        batch = await enough.request_batch(bench=False)
        assert batch is not None
        assert (batch["concurrency"], batch["dev_hash"], batch["base_hash"]) == (2, 256, 128)
        uncapped = await unknown.request_batch(bench=False)
        assert uncapped is not None
        assert uncapped["concurrency"] == threads
