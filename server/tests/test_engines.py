"""Registering an Engine and pinning Revisions against its server-side mirror."""

from http import HTTPStatus
from typing import TYPE_CHECKING

from sqlalchemy import text
from stub_engine import StubEngineRepo
from test_networks import upload as upload_network

from conftest import draft, raw_worker

# The Reference NPS of the stub engine's tuning profile.
TUNE_NPS = 750_000

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncConnection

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
        "datagen_command": None,
        "datagen_extra_args": "",
        "datagen_build_profile": None,
        "build_profiles": [
            {
                "name": "default",
                "build_dir": "src",
                "make_targets": [],
                "make_variables": [],
                "network_make_variable": "EVALFILE",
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
        "presets": [],
        "owners": ["ada"],
        "forks": [],
        "credential_set_at": None,
        "archived_at": None,
        "tests": {"running": 0, "queued": 0, "total": 0, "last_created_at": None},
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
        assert test["dev"] == {
            "ref": dev_ref,
            "sha": dev_sha,
            "bench": 7654321,
            "bench_typed": False,
        }
        assert test["base"] == {
            "ref": "v1",
            "sha": base_sha,
            "bench": 1234567,
            "bench_typed": False,
        }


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
        json=draft(
            {
                "engine": "stub",
                "dev_ref": "no-such-branch",
                "base_ref": "main",
                "tc": "10+0.1",
                "games": 12,
            }
        ),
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


async def test_an_engine_may_take_the_slug_books(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Books lives under Settings, beside Engines, so no page shares an Engine's slug.
    Registering takes the slug, and renaming back to it covers the rename path."""
    await instance.create_first_admin()
    engine = await instance.register_engine(stub_engine.url, name="Books")
    assert engine["slug"] == "books"

    away = await instance.client.patch("/api/v1/engines/books", json={"slug": "openings"})
    back = await instance.client.patch("/api/v1/engines/openings", json={"slug": "books"})

    assert away.status_code == HTTPStatus.OK, away.text
    assert back.status_code == HTTPStatus.OK, back.text
    assert back.json()["slug"] == "books"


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


async def test_a_rust_engine_registers_with_its_compilers_flags_and_operating_systems(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()

    response = await instance.client.post(
        "/api/v1/engines",
        json={
            "name": "Rusty",
            "repo_url": stub_engine.url,
            "compilers": [{"compiler": "rust", "min_version": "1.80"}],
            "cpu_flags": ["avx2", "bmi2"],
            "oses": ["linux"],
            "make_variables": ["PGO=off"],
        },
    )

    assert response.status_code == HTTPStatus.CREATED, response.text
    profile = response.json()["build_profiles"][0]
    assert profile["compilers"] == [{"compiler": "rust", "min_version": "1.80"}]
    assert profile["cpu_flags"] == ["avx2", "bmi2"]
    assert profile["oses"] == ["linux"]
    assert profile["make_variables"] == ["PGO=off"]


async def test_make_variables_are_variables_the_worker_does_not_set_itself(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()

    for make_variables in (["-f", "/etc/passwd"], ["EXE=other"], ["CC=tcc"], ["A=b\nc"]):
        response = await instance.client.post(
            "/api/v1/engines",
            json={"name": "Stub", "repo_url": stub_engine.url, "make_variables": make_variables},
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, make_variables


async def test_a_build_profile_builds_the_make_targets_it_names_in_order(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """None by default, which builds make's default target; duplicates kept as typed."""
    await instance.register_stub_engine(stub_engine)

    added = await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={"name": "pgo", "make_targets": ["profile-build", "strip", "strip"]},
    )
    edited = await instance.client.patch(
        "/api/v1/engines/stub/profiles/default", json={"make_targets": ["build"]}
    )

    assert added.status_code == HTTPStatus.CREATED, added.text
    assert edited.status_code == HTTPStatus.OK, edited.text
    default, pgo = edited.json()["build_profiles"]
    assert (default["make_targets"], pgo["make_targets"]) == (
        ["build"],
        ["profile-build", "strip", "strip"],
    )
    entry = (await instance.client.get("/api/v1/audit")).json()["items"][0]
    assert entry["details"]["make_targets"] == {"from": [], "to": ["build"]}


async def test_make_targets_are_refused_when_make_would_misread_them_or_there_are_too_many(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """A bad word and too many words on create and on edit; the full table of words is
    in `test_builds.py`."""
    await instance.register_stub_engine(stub_engine)

    for make_targets in (["-f"], ["all"] * 9):
        created = await instance.client.post(
            "/api/v1/engines/stub/profiles", json={"name": "bad", "make_targets": make_targets}
        )
        edited = await instance.client.patch(
            "/api/v1/engines/stub/profiles/default", json={"make_targets": make_targets}
        )
        assert created.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, make_targets
        assert edited.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, make_targets


async def test_a_build_profile_names_its_network_make_variable_or_none(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """One scenario for each way a request sets the variable: a custom name or an
    explicit null on create, a null and a name on edit, and an edit that leaves it out
    and so keeps it."""
    await instance.register_stub_engine(stub_engine)

    custom = await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={"name": "nnue", "network_make_variable": "NNUE_FILE"},
    )
    bundled = await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={"name": "bundled", "network_make_variable": None},
    )
    edited = await instance.client.patch(
        "/api/v1/engines/stub/profiles/default", json={"network_make_variable": None}
    )
    restored = await instance.client.patch(
        "/api/v1/engines/stub/profiles/bundled", json={"network_make_variable": "EVALFILE"}
    )
    untouched = await instance.client.patch(
        "/api/v1/engines/stub/profiles/nnue", json={"check_bench": False}
    )

    assert custom.status_code == HTTPStatus.CREATED, custom.text
    assert bundled.status_code == HTTPStatus.CREATED, bundled.text
    assert bundled.json()["build_profiles"][-1]["network_make_variable"] is None
    assert edited.status_code == HTTPStatus.OK, edited.text
    assert restored.status_code == HTTPStatus.OK, restored.text
    profiles = {p["name"]: p["network_make_variable"] for p in untouched.json()["build_profiles"]}
    assert profiles == {"default": None, "nnue": "NNUE_FILE", "bundled": "EVALFILE"}
    edits = [
        entry["details"]
        for entry in (await instance.client.get("/api/v1/audit")).json()["items"]
        if entry["action"] == "build_profile.edited"
    ]
    assert [(e["profile"], e.get("network_make_variable")) for e in edits] == [
        ("nnue", None),
        ("bundled", {"from": None, "to": "EVALFILE"}),
        ("default", {"from": "EVALFILE", "to": None}),
    ]


async def test_an_invalid_network_make_variable_is_refused_with_a_problem(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Creating and editing a profile take the name through separate request models. The
    names a `MakeVariable` refuses are tabled in `test_builds.py`."""
    await instance.register_stub_engine(stub_engine)

    created = await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={"name": "nnue", "network_make_variable": "EVALFILE=nn.bin"},
    )
    edited = await instance.client.patch(
        "/api/v1/engines/stub/profiles/default", json={"network_make_variable": "EXE"}
    )

    for response in (created, edited):
        assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, response.text
        assert response.headers["content-type"] == "application/problem+json"


async def test_make_variables_may_not_set_the_profiles_own_network_make_variable(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """The worker sets that variable to the Network's path. One case for each request
    that can bring the two together: creating a profile with both, editing in make
    variables that set the variable, and editing in the variable a make variable sets.
    A profile that sets no variable may pass EVALFILE itself."""
    await instance.register_stub_engine(stub_engine)
    await instance.client.patch(
        "/api/v1/engines/stub/profiles/default", json={"make_variables": ["NNUE=nn.bin"]}
    )

    created = await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={"name": "nnue", "make_variables": ["EVALFILE=nn.bin"]},
    )
    variables_edited = await instance.client.patch(
        "/api/v1/engines/stub/profiles/default", json={"make_variables": ["EVALFILE=nn.bin"]}
    )
    variable_edited = await instance.client.patch(
        "/api/v1/engines/stub/profiles/default", json={"network_make_variable": "NNUE"}
    )
    bundled = await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={
            "name": "bundled",
            "make_variables": ["EVALFILE=nn.bin"],
            "network_make_variable": None,
        },
    )

    for response in (created, variables_edited, variable_edited):
        assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, response.text
        assert response.json()["type"] == "network-make-variable-in-make-variables"
    assert bundled.status_code == HTTPStatus.CREATED, bundled.text
    engine = (await instance.client.get("/api/v1/engines/stub")).json()
    [default] = [p for p in engine["build_profiles"] if p["name"] == "default"]
    assert (default["make_variables"], default["network_make_variable"]) == (
        ["NNUE=nn.bin"],
        "EVALFILE",
    )


async def test_a_profile_saved_with_the_clash_still_takes_other_edits(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    """Profiles saved before make variables were checked against the variable."""
    await instance.register_stub_engine(stub_engine)
    await connection.execute(
        text("UPDATE build_profiles SET make_variables = ARRAY['EVALFILE=nn.bin']")
    )

    # As the profile form sends it: every field, the clashing two unchanged.
    edited = await instance.client.patch(
        "/api/v1/engines/stub/profiles/default",
        json={
            "name": "renamed",
            "make_variables": ["EVALFILE=nn.bin"],
            "network_make_variable": "EVALFILE",
        },
    )

    assert edited.status_code == HTTPStatus.OK, edited.text


async def test_a_renamed_engine_redirects_from_its_old_slug(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)

    renamed = await instance.client.patch("/api/v1/engines/stub", json={"slug": "stubby"})

    assert renamed.status_code == HTTPStatus.OK, renamed.text
    assert renamed.json()["slug"] == "stubby"
    old = await instance.client.get("/api/v1/engines/stub/revision", params={"ref": "main"})
    assert old.status_code == HTTPStatus.PERMANENT_REDIRECT
    assert old.headers["location"] == "/api/v1/engines/stubby/revision?ref=main"
    followed = await instance.client.get("/api/v1/engines/stub", follow_redirects=True)
    assert followed.json()["slug"] == "stubby"
    # Tests may still name it by its old slug, and nothing else may take that slug.
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main")
    assert test["engine"] == "stubby"
    listed = await instance.client.get("/api/v1/tests", params={"engine": "stub"})
    assert [t["id"] for t in listed.json()["items"]] == [test["id"]]
    taken = await instance.client.post(
        "/api/v1/engines", json={"name": "Stub", "repo_url": stub_engine.url}
    )
    assert taken.status_code == HTTPStatus.CONFLICT
    assert taken.json()["type"] == "engine-exists"


async def test_an_engine_can_be_renamed_back_to_an_old_slug(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await instance.client.patch("/api/v1/engines/stub", json={"slug": "stubby"})

    back = await instance.client.patch("/api/v1/engines/stubby", json={"slug": "stub"})

    assert back.status_code == HTTPStatus.OK, back.text
    old = await instance.client.get("/api/v1/engines/stubby")
    assert old.status_code == HTTPStatus.PERMANENT_REDIRECT
    assert old.headers["location"] == "/api/v1/engines/stub"


async def test_owners_edit_the_engine_and_the_audit_log_records_what_changed(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    moved = stub_engine.path.with_name("moved.git")
    stub_engine.path.rename(moved)

    response = await instance.client.patch(
        "/api/v1/engines/stub",
        json={
            "name": "Stub Two",
            "repo_url": moved.as_uri(),
            "default_base_ref": "patch",
            "reference_nps": 2_000_000,
        },
    )

    assert response.status_code == HTTPStatus.OK, response.text
    engine = response.json()
    assert (engine["name"], engine["repo_url"]) == ("Stub Two", moved.as_uri())
    assert (engine["default_base_ref"], engine["reference_nps"]) == ("patch", 2_000_000)
    await instance.create_test("stub", dev_ref="patch", base_ref="main")
    entry = (await instance.client.get("/api/v1/audit")).json()["items"][0]
    assert entry["action"] == "engine.edited"
    assert entry["details"]["reference_nps"] == {"from": 1_000_000, "to": 2_000_000}
    assert entry["details"]["name"] == {"from": "Stub", "to": "Stub Two"}


async def test_only_owners_and_approvers_edit_an_engine(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    carol = await instance.join("carol", role="approver")

    by_member = await bob.patch("/api/v1/engines/stub", json={"reference_nps": 5})
    by_approver = await carol.patch("/api/v1/engines/stub", json={"reference_nps": 5})

    assert by_member.status_code == HTTPStatus.FORBIDDEN
    assert by_member.json()["type"] == "engine-forbidden"
    assert by_approver.status_code == HTTPStatus.OK, by_approver.text


async def test_owners_add_co_owners_who_may_edit_and_approvers_reassign_owners(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    carol = await instance.join("carol", role="approver")
    dave = await instance.join("dave")

    added = await instance.client.post("/api/v1/engines/stub/owners", json={"username": "bob"})
    assert added.json()["owners"] == ["ada", "bob"]
    edited = await bob.patch("/api/v1/engines/stub", json={"default_base_ref": "patch"})
    assert edited.status_code == HTTPStatus.OK, edited.text
    # A co-owner may step down but not remove another Owner; an approver may.
    removing_ada = await bob.delete("/api/v1/engines/stub/owners/ada")
    assert removing_ada.status_code == HTTPStatus.FORBIDDEN
    assert (
        await dave.post("/api/v1/engines/stub/owners", json={"username": "dave"})
    ).status_code == (HTTPStatus.FORBIDDEN)
    reassigned = await carol.delete("/api/v1/engines/stub/owners/ada")
    assert reassigned.json()["owners"] == ["bob"]
    last = await bob.delete("/api/v1/engines/stub/owners/bob")
    assert last.status_code == HTTPStatus.CONFLICT
    assert last.json()["type"] == "last-owner"
    actions = [e["action"] for e in (await carol.get("/api/v1/audit")).json()["items"]]
    assert actions[:3] == ["engine.owner_removed", "engine.edited", "engine.owner_added"]


async def test_an_archived_engine_is_read_only_and_takes_no_tests_until_unarchived(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await instance.register_engine(stub_engine.url, name="Other")

    archived = await instance.client.post("/api/v1/engines/stub/archive")

    assert archived.json()["archived_at"] == "2026-01-01T12:00:00Z"
    edit = await instance.client.patch("/api/v1/engines/stub", json={"reference_nps": 5})
    assert edit.status_code == HTTPStatus.CONFLICT
    assert edit.json()["type"] == "engine-archived"
    test = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {"engine": "stub", "dev_ref": "patch", "base_ref": "main", "tc": "10+0.1", "games": 2}
        ),
    )
    assert test.json()["type"] == "engine-archived"
    live = await instance.client.get("/api/v1/engines", params={"archived": False})
    assert [e["slug"] for e in live.json()["items"]] == ["other"]
    gone = await instance.client.get("/api/v1/engines", params={"archived": True})
    assert [e["slug"] for e in gone.json()["items"]] == ["stub"]
    assert (await instance.client.get("/api/v1/engines")).json()["total"] == 2  # both Engines
    unarchived = await instance.client.post("/api/v1/engines/stub/unarchive")
    assert unarchived.json()["archived_at"] is None
    await instance.create_test("stub", dev_ref="patch", base_ref="main")


async def test_the_engines_list_counts_each_engines_tests(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    first = await instance.create_test("stub", dev_ref="patch", base_ref="main")
    await instance.client.post(f"/api/v1/tests/{first['id']}/cancel")
    await instance.create_test("stub", dev_ref="patch", base_ref="main")

    engine = (await instance.client.get("/api/v1/engines")).json()["items"][0]

    assert engine["tests"] == {
        "running": 0,
        "queued": 1,
        "total": 2,
        "last_created_at": "2026-01-01T12:00:00Z",
    }


async def test_a_members_dev_revisions_come_from_their_fork(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    fork = StubEngineRepo.create(tmp_path / "hosts" / "bob-fork.git")
    fork_sha = fork.commit(bench=2222222, message="Bob's idea", branch="idea")

    saved = await bob.put("/api/v1/engines/stub/fork", json={"url": fork.url})

    assert saved.status_code == HTTPStatus.OK, saved.text
    assert saved.json()["forks"] == [{"username": "bob", "url": fork.url}]
    resolved = await bob.get("/api/v1/engines/stub/revision", params={"ref": "idea", "fork": True})
    assert resolved.json() == {"ref": "idea", "sha": fork_sha, "bench": 2222222, "from_fork": True}
    created = await bob.post(
        "/api/v1/tests",
        json=draft(
            {"engine": "stub", "dev_ref": "idea", "base_ref": "main", "tc": "10+0.1", "games": 2}
        ),
    )
    assert created.status_code == HTTPStatus.CREATED, created.text
    assert created.json()["dev"]["sha"] == fork_sha
    # The Base, and other members' Dev Revisions, still come from the Engine's repo.
    assert created.json()["base"]["sha"] == stub_engine.sha("main")
    theirs = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {"engine": "stub", "dev_ref": "idea", "base_ref": "main", "tc": "10+0.1", "games": 2}
        ),
    )
    assert theirs.json()["type"] == "revision-not-found"
    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch(bench=False)
    assert batch is not None
    assert (batch["dev"]["repo_url"], batch["base"]["repo_url"]) == (fork.url, stub_engine.url)


async def test_a_dev_revision_missing_from_the_fork_comes_from_the_engines_repo(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await instance.register_stub_engine(stub_engine)
    fork = StubEngineRepo.create(tmp_path / "hosts" / "ada-fork.git", bench=3333333)
    await instance.client.put("/api/v1/engines/stub/fork", json={"url": fork.url})

    resolved = await instance.client.get(
        "/api/v1/engines/stub/revision", params={"ref": "patch", "fork": True}
    )

    assert resolved.json()["from_fork"] is False
    assert resolved.json()["sha"] == stub_engine.sha("patch")
    removed = await instance.client.delete("/api/v1/engines/stub/fork")
    assert removed.json()["forks"] == []


async def test_build_profiles_are_added_edited_made_default_and_deleted(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)

    added = await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={
            "name": "tune",
            "build_dir": "src",
            "make_variables": ["TUNE=1"],
            "reference_nps": 500_000,
        },
    )
    assert added.status_code == HTTPStatus.CREATED, added.text
    assert [p["name"] for p in added.json()["build_profiles"]] == ["default", "tune"]
    edited = await instance.client.patch(
        "/api/v1/engines/stub/profiles/tune",
        json={"reference_nps": None, "check_bench": False, "is_default": True},
    )
    assert edited.status_code == HTTPStatus.OK, edited.text
    tune = edited.json()["build_profiles"][1]
    assert (tune["reference_nps"], tune["check_bench"], tune["is_default"]) == (None, False, True)
    assert edited.json()["build_profiles"][0]["is_default"] is False
    default = await instance.client.delete("/api/v1/engines/stub/profiles/tune")
    assert default.json()["type"] == "build-profile-default"
    deleted = await instance.client.delete("/api/v1/engines/stub/profiles/default")
    assert deleted.status_code == HTTPStatus.OK, deleted.text
    assert [p["name"] for p in deleted.json()["build_profiles"]] == ["tune"]
    entry = (await instance.client.get("/api/v1/audit")).json()["items"][1]
    assert entry["action"] == "build_profile.edited"
    assert entry["details"]["reference_nps"] == {"from": 500_000, "to": None}
    assert entry["details"]["default_profile"] == {"from": "default", "to": "tune"}
    assert "is_default" not in entry["details"]


async def test_a_build_profile_tests_were_built_with_stays(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await instance.client.post("/api/v1/engines/stub/profiles", json={"name": "tune"})
    await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {
                "engine": "stub",
                "dev_ref": "patch",
                "base_ref": "main",
                "dev_profile": "tune",
                "tc": "10+0.1",
                "games": 2,
            }
        ),
    )

    response = await instance.client.delete("/api/v1/engines/stub/profiles/tune")

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["type"] == "build-profile-in-use"


async def test_each_side_builds_with_its_chosen_profile(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Dev's profile gives the test its Reference NPS; each side's profile says whether
    its bench is checked against its commit and how it is built."""
    await instance.register_stub_engine(stub_engine)
    unbenched = stub_engine.commit(
        bench=999, message="No bench line", branch="wip", bench_line=False
    )
    await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={
            "name": "tune",
            "build_dir": "src",
            "make_targets": ["profile-build"],
            "make_variables": ["TUNE=1"],
            "reference_nps": TUNE_NPS,
            "check_bench": False,
        },
    )

    response = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {
                "engine": "stub",
                "dev_ref": "wip",
                "base_ref": "main",
                "dev_profile": "tune",
                "tc": "10+0.1",
                "games": 2,
            }
        ),
    )

    assert response.status_code == HTTPStatus.CREATED, response.text
    test = response.json()
    assert test["dev"] == {"ref": "wip", "sha": unbenched, "bench": None, "bench_typed": False}
    assert test["reference_nps"] == TUNE_NPS
    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch(bench=False)
    assert batch is not None
    assert (batch["dev"]["make_variables"], batch["base"]["make_variables"]) == (["TUNE=1"], [])
    assert (batch["dev"]["make_targets"], batch["base"]["make_targets"]) == (["profile-build"], [])


async def test_a_test_keeps_building_as_it_was_set_up_when_its_engine_changes(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Every setting is snapshotted when a test is created: later edits to its Build
    profile or repo change only the tests created after them."""
    await instance.register_stub_engine(stub_engine)
    await instance.client.patch(
        "/api/v1/engines/stub/profiles/default",
        json={"make_targets": ["build"], "make_variables": ["A=1"]},
    )
    uploaded = await upload_network(instance.client, b"weights")
    assert uploaded.status_code == HTTPStatus.CREATED, uploaded.text
    network = uploaded.json()["sha256"]
    await instance.create_test("stub", dev_ref="patch", base_ref="main", dev_network=network)
    moved = stub_engine.path.with_name("moved.git")
    stub_engine.path.rename(moved)
    stub_engine.path.symlink_to(moved)  # the old URL still serves the commits

    edited = await instance.client.patch(
        "/api/v1/engines/stub/profiles/default",
        json={
            "build_dir": ".",
            "make_targets": ["profile-build"],
            "make_variables": ["A=2"],
            "network_make_variable": None,
            "oses": ["windows"],
        },
    )
    repointed = await instance.client.patch(
        "/api/v1/engines/stub", json={"repo_url": moved.as_uri()}
    )

    assert edited.status_code == HTTPStatus.OK, edited.text
    assert repointed.status_code == HTTPStatus.OK, repointed.text
    token = (await instance.new_worker_token())["token"]
    # A Linux worker still qualifies, though the profile now allows only Windows.
    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch(bench=False)
    assert batch is not None
    dev = batch["dev"]
    assert (dev["build_dir"], dev["make_targets"], dev["make_variables"]) == (
        "src",
        ["build"],
        ["A=1"],
    )
    assert batch["dev"]["network"] == {"sha256": network, "make_variable": "EVALFILE"}
    assert batch["dev"]["repo_url"] == stub_engine.url
