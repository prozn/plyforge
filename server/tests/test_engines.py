"""Registering an Engine and pinning Revisions against its server-side mirror."""

from http import HTTPStatus
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, StartInstance


async def test_a_member_registers_an_engine_as_its_owner_with_a_default_build_profile(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()

    engine = await instance.register_engine(stub_engine.url, name="Stub Engine")

    assert engine == {
        "slug": "stub-engine",
        "name": "Stub Engine",
        "repo_url": stub_engine.url,
        "default_base_ref": "main",
        "reference_nps": 1_000_000,
        "build_profiles": [
            {
                "name": "default",
                "build_dir": "src",
                "is_default": True,
                "reference_nps": None,
                "check_bench": True,
                "compilers": [
                    {"compiler": "gcc", "min_version": None},
                    {"compiler": "clang", "min_version": None},
                ],
                "cpu_flags": [],
                "oses": [],
            }
        ],
        "owners": ["ada"],
    }
    listed = await instance.client.get("/api/v1/engines")
    assert listed.json()["items"] == [engine]
    assert (await instance.client.get("/api/v1/engines/stub-engine")).json() == engine


async def test_revisions_resolve_to_pinned_commits(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    base_sha = stub_engine.sha("main")
    stub_engine.tag("v1")
    dev_sha = stub_engine.commit(bench=7654321, message="Faster search", branch="patch")
    await instance.register_engine(stub_engine.url)

    for dev_ref in ("patch", dev_sha, dev_sha[:7]):
        test = await instance.create_test("stub", dev_ref=dev_ref, base_ref="v1")
        assert test["dev"] == {"ref": dev_ref, "sha": dev_sha, "bench": 7654321}
        assert test["base"] == {"ref": "v1", "sha": base_sha, "bench": 1234567}


async def test_revisions_resolve_against_the_latest_commits(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """The mirror is fetched when a test is created, not only at registration."""
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    newer = stub_engine.commit(bench=1111111, message="Pushed after registering")

    test = await instance.create_test("stub", dev_ref="main", base_ref="main")

    assert test["dev"]["sha"] == newer


async def test_an_unknown_revision_is_refused(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)

    response = await instance.client.post(
        "/api/v1/tests",
        json={
            "engine": "stub",
            "dev_ref": "no-such-branch",
            "base_ref": "main",
            "tc": "10+0.1",
            "games": 12,
        },
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert response.json()["type"] == "revision-not-found"
    assert "no-such-branch" in response.json()["detail"]


async def test_an_unreachable_repo_is_refused(instance: Instance, tmp_path: Path) -> None:
    await instance.create_first_admin()

    response = await instance.client.post(
        "/api/v1/engines",
        json={"name": "Ghost", "repo_url": (tmp_path / "missing.git").as_uri()},
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert response.json()["type"] == "repo-unreachable"
    assert (await instance.client.get("/api/v1/engines")).json()["total"] == 0


async def test_engine_names_are_unique(instance: Instance, stub_engine: StubEngineRepo) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)

    again = await instance.client.post(
        "/api/v1/engines", json={"name": "stub", "repo_url": stub_engine.url}
    )

    assert again.status_code == HTTPStatus.CONFLICT
    assert again.json()["type"] == "engine-exists"


async def test_signed_out_visitors_cannot_register_engines(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    response = await instance.client.post(
        "/api/v1/engines", json={"name": "Stub", "repo_url": stub_engine.url}
    )

    assert response.status_code == HTTPStatus.UNAUTHORIZED


async def test_local_repos_are_refused_unless_the_instance_allows_them(
    start_instance: StartInstance, stub_engine: StubEngineRepo
) -> None:
    async with start_instance(allow_file_repos=False) as instance:
        await instance.create_first_admin()

        response = await instance.client.post(
            "/api/v1/engines", json={"name": "Stub", "repo_url": stub_engine.url}
        )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert response.json()["type"] == "repo-url-not-allowed"


async def test_the_build_directory_stays_inside_the_repo(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()

    for build_dir in ("../outside", "src/../..", "/etc", "src//x"):
        response = await instance.client.post(
            "/api/v1/engines",
            json={"name": "Stub", "repo_url": stub_engine.url, "build_dir": build_dir},
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, build_dir
