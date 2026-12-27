"""Private repos: an Engine's read credential, which the instance fetches with and
workers build with, and which never leaves the instance any other way."""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import pytest
from private_git_host import PrivateGitHost
from stub_engine import DATAGEN_COMMAND, StubEngineRepo

from conftest import PATCH_BENCH, draft, hello, raw_worker

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from conftest import Instance, StartInstance, StartWorker
    from plyforge.db import Database

GAMES = 12
TOKEN = "glpat-private-read"  # noqa: S105  # the fake host's token


@pytest.fixture
def private_host(tmp_path: Path) -> Iterator[PrivateGitHost]:
    with PrivateGitHost(tmp_path / "private", token=TOKEN) as host:
        yield host


@pytest.fixture
def private_engine(private_host: PrivateGitHost) -> StubEngineRepo:
    """The stub engine, with a `patch` branch, in a repo only the token can read."""
    repo = StubEngineRepo.create(private_host.root / "stub-engine.git")
    repo.commit(bench=PATCH_BENCH, message="Faster search", branch="patch")
    return repo


async def _register(instance: Instance, url: str, **body: object) -> dict:
    response = await instance.client.post(
        "/api/v1/engines", json={"name": "Stub", "repo_url": url, "build_dir": "src", **body}
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()


async def test_a_private_engine_is_built_and_played_with_its_read_credential(
    instance: Instance,
    private_host: PrivateGitHost,
    private_engine: StubEngineRepo,
    start_worker: StartWorker,
) -> None:
    await instance.create_first_admin()
    url = private_host.url("stub-engine.git")

    engine = await _register(instance, url, credential=TOKEN, confirm_unverified=True)

    assert engine["credential_set_at"] == "2026-01-01T12:00:00Z"
    assert TOKEN not in str(engine)
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=GAMES)
    assert test["dev"]["sha"] == private_engine.sha("patch")
    token = (await instance.new_worker_token())["token"]
    async with start_worker(token, threads=2) as worker:
        assert await worker.work_once() is None  # built both sides, played a Batch
    played = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert played["state"] == "finished"
    assert played["results"]["games"] == GAMES


async def test_a_private_repo_cannot_be_registered_without_its_credential(
    instance: Instance, private_host: PrivateGitHost, private_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    url = private_host.url("stub-engine.git")

    without = await instance.client.post("/api/v1/engines", json={"name": "Stub", "repo_url": url})
    wrong = await instance.client.post(
        "/api/v1/engines",
        json={"name": "Stub", "repo_url": url, "credential": "nope", "confirm_unverified": True},
    )

    assert without.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert without.json()["type"] == "repo-unreachable"
    assert wrong.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert wrong.json()["type"] == "repo-unreachable"


async def test_workers_receive_the_credential_with_their_batch(
    instance: Instance, private_host: PrivateGitHost, private_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await _register(
        instance, private_host.url("stub-engine.git"), credential=TOKEN, confirm_unverified=True
    )
    await instance.create_test("stub", dev_ref="patch", base_ref="main")
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=2, worker_id=uuid.uuid4()) as worker:
        batch = await worker.request_batch(bench=False)

    assert batch is not None
    assert batch["dev"]["credential"] == TOKEN
    assert batch["base"]["credential"] == TOKEN


async def test_a_credential_needs_confirming_unless_it_is_verified_read_only(
    instance: Instance, private_host: PrivateGitHost, private_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    url = private_host.url("stub-engine.git")

    unconfirmed = await instance.client.post(
        "/api/v1/engines", json={"name": "Stub", "repo_url": url, "credential": TOKEN}
    )

    assert unconfirmed.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert unconfirmed.json()["type"] == "credential-unverified"
    assert (await instance.client.get("/api/v1/engines")).json()["total"] == 0


@pytest.mark.parametrize(
    ("scopes", "verified"),
    [
        ((), True),
        (("read:org", "read:user"), True),
        (("repo",), False),
        (("public_repo", "read:org"), False),
    ],
)
async def test_github_classic_tokens_are_verified_read_only_by_their_scopes(
    instance: Instance, scopes: tuple[str, ...], verified: bool
) -> None:
    """A verified token goes on to the clone, which this offline test can't reach."""
    await instance.create_first_admin()
    token = instance.github.classic_token(*scopes)

    response = await instance.client.post(
        "/api/v1/engines",
        json={
            "name": "Stub",
            "repo_url": "https://github.com/octo/private-engine.invalid",
            "credential": token,
        },
    )

    expected = "repo-unreachable" if verified else "credential-unverified"
    assert response.json()["type"] == expected


async def test_fine_grained_github_tokens_cannot_be_verified(instance: Instance) -> None:
    await instance.create_first_admin()

    response = await instance.client.post(
        "/api/v1/engines",
        json={
            "name": "Stub",
            "repo_url": "https://github.com/octo/private-engine.invalid",
            "credential": instance.github.fine_grained_token(),
        },
    )

    assert response.json()["type"] == "credential-unverified"


async def test_an_owner_sets_and_replaces_the_credential_without_ever_reading_it(
    instance: Instance, private_host: PrivateGitHost, private_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    url = private_host.url("stub-engine.git")
    await _register(instance, url, credential=TOKEN, confirm_unverified=True)
    private_host.token = "rotated-token"  # noqa: S105  # the fake host's new token
    instance.clock.advance(timedelta(days=1))

    stale = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {"engine": "stub", "dev_ref": "patch", "base_ref": "main", "tc": "10+0.1", "games": 2}
        ),
    )
    replaced = await instance.client.put(
        "/api/v1/engines/stub/credential",
        json={"credential": "rotated-token", "confirm_unverified": True},
    )

    assert stale.json()["type"] == "repo-unreachable"
    assert replaced.status_code == HTTPStatus.OK, replaced.text
    assert replaced.json()["credential_set_at"] == "2026-01-02T12:00:00Z"
    assert "rotated-token" not in replaced.text
    await instance.create_test("stub", dev_ref="patch", base_ref="main")
    audit = (await instance.client.get("/api/v1/audit")).json()["items"]
    credential_entries = [e for e in audit if e["action"] == "engine.credential_set"]
    assert [e["details"] for e in credential_entries] == [{"credential": "set"}]
    assert "rotated-token" not in str(audit)
    assert TOKEN not in str(audit)


async def test_a_credential_that_cannot_read_the_repo_is_refused(
    instance: Instance, private_host: PrivateGitHost, private_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await _register(
        instance, private_host.url("stub-engine.git"), credential=TOKEN, confirm_unverified=True
    )

    response = await instance.client.put(
        "/api/v1/engines/stub/credential",
        json={"credential": "wrong-token", "confirm_unverified": True},
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert response.json()["type"] == "repo-unreachable"
    assert (await instance.client.get("/api/v1/engines/stub")).json()[
        "credential_set_at"
    ] == "2026-01-01T12:00:00Z"


async def test_api_tokens_cannot_set_a_credential(
    instance: Instance, private_host: PrivateGitHost, private_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await _register(
        instance, private_host.url("stub-engine.git"), credential=TOKEN, confirm_unverified=True
    )
    created = await instance.client.post(
        "/api/v1/api-tokens", json={"label": "script", "scope": "write"}
    )
    headers = {"Authorization": f"Bearer {created.json()['token']}"}
    script = await instance.browser()

    put = await script.put(
        "/api/v1/engines/stub/credential",
        json={"credential": TOKEN, "confirm_unverified": True},
        headers=headers,
    )
    registered = await script.post(
        "/api/v1/engines",
        json={
            "name": "Other",
            "repo_url": private_host.url("stub-engine.git"),
            "credential": TOKEN,
            "confirm_unverified": True,
        },
        headers=headers,
    )

    assert put.status_code == HTTPStatus.FORBIDDEN
    assert put.json()["type"] == "session-required"
    assert registered.status_code == HTTPStatus.FORBIDDEN
    assert registered.json()["type"] == "session-required"


async def test_a_fork_on_another_host_never_receives_the_credential(
    instance: Instance,
    private_host: PrivateGitHost,
    private_engine: StubEngineRepo,
    tmp_path: Path,
) -> None:
    """Any member may save a fork, so a fork elsewhere could be a server they control."""
    await instance.create_first_admin()
    await _register(
        instance, private_host.url("stub-engine.git"), credential=TOKEN, confirm_unverified=True
    )
    bob = await instance.join("bob")
    with PrivateGitHost(tmp_path / "elsewhere", token=TOKEN) as elsewhere:
        StubEngineRepo.create(elsewhere.root / "fork.git")
        refused = await bob.put(
            "/api/v1/engines/stub/fork", json={"url": elsewhere.url("fork.git")}
        )
    public_fork = StubEngineRepo.create(tmp_path / "hosts" / "bob-fork.git")
    public_fork.commit(bench=PATCH_BENCH, message="Bob's idea", branch="idea")
    saved = await bob.put("/api/v1/engines/stub/fork", json={"url": public_fork.url})
    created = await bob.post(
        "/api/v1/tests",
        json=draft(
            {"engine": "stub", "dev_ref": "idea", "base_ref": "main", "tc": "10+0.1", "games": 2}
        ),
    )
    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch(bench=False)

    # Without the credential, the other host turns the fork away.
    assert refused.json()["type"] == "repo-unreachable"
    assert saved.status_code == HTTPStatus.OK, saved.text
    assert created.status_code == HTTPStatus.CREATED, created.text
    assert batch is not None
    assert (batch["dev"]["repo_url"], batch["dev"]["credential"]) == (public_fork.url, None)
    assert batch["base"]["credential"] == TOKEN


async def test_moving_the_repo_to_another_host_drops_the_credential(
    instance: Instance,
    private_host: PrivateGitHost,
    private_engine: StubEngineRepo,
    tmp_path: Path,
) -> None:
    await instance.create_first_admin()
    await _register(
        instance, private_host.url("stub-engine.git"), credential=TOKEN, confirm_unverified=True
    )
    with PrivateGitHost(tmp_path / "elsewhere", token=TOKEN) as elsewhere:
        StubEngineRepo.create(elsewhere.root / "moved.git")
        moved = await instance.client.patch(
            "/api/v1/engines/stub", json={"repo_url": elsewhere.url("moved.git")}
        )
        # The new host's requests carry no credential until one is set for it.
        assert elsewhere.requests == []
        reset = await instance.client.put(
            "/api/v1/engines/stub/credential",
            json={"credential": TOKEN, "confirm_unverified": True},
        )

    assert moved.status_code == HTTPStatus.OK, moved.text
    assert moved.json()["credential_set_at"] is None
    assert reset.status_code == HTTPStatus.OK, reset.text


async def test_public_rest_and_both_streams_redact_private_revisions_and_worker_details(
    instance: Instance, private_host: PrivateGitHost, private_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    repo = private_host.url("stub-engine.git")
    await _register(instance, repo, credential=TOKEN, confirm_unverified=True)
    saved = await instance.client.put(
        "/api/v1/engines/stub/fork", json={"url": private_engine.path.as_uri()}
    )
    assert saved.status_code == HTTPStatus.OK, saved.text
    await instance.client.patch("/api/v1/instance/settings", json={"public_view": True})
    sha = private_engine.sha("patch")
    test_id = (
        await instance.create_test("stub", dev_ref=f"{sha}~0", base_ref="main~0", games=200)
    )["id"]
    token = (await instance.new_worker_token("private token label"))["token"]

    visitor = await instance.browser()
    engine = (await visitor.get("/api/v1/engines/stub")).json()
    assert engine["repo_url"] is None
    assert engine["forks"] == []
    assert engine["build_profiles"] == saved.json()["build_profiles"]
    assert engine == (await visitor.get("/api/v1/engines")).json()["items"][0]

    path = f"/api/v1/tests/{test_id}"
    worker_id = uuid.UUID("cafe1234-789a-4bcd-8ef0-123456789abc")
    async with raw_worker(
        instance,
        token,
        threads=1,
        worker_id=worker_id,
        hello_body=hello(threads=1, name="private-hostname"),
    ) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        playing = (await visitor.get("/api/v1/workers")).json()["items"][0]
        async with (
            instance.events("/api/v1/events", browser=visitor) as fleet,
            instance.events(f"{path}/events", browser=visitor) as one,
            instance.events(f"{path}/events") as member,
        ):
            failed = await worker.client.post(
                f"/worker/batch/{batch['id']}/failure",
                json={"failed": "dev", "error": f"fatal: {repo}", "log": "private build log tail"},
            )
            assert failed.status_code == HTTPStatus.OK, failed.text
            snapshot = (await visitor.get(path)).json()
            assert (await fleet.next_event())["test"] == snapshot
            assert (await one.next_event())["test"] == snapshot
            member_test = (await member.next_event())["test"]
            assert member_test["dev"]["sha"] == sha
            assert snapshot["dev"]["ref"] == snapshot["dev"]["sha"] == sha[:8]
            assert playing["current_test"]["dev_ref"] == snapshot["dev"]["ref"]
            assert snapshot["base"]["ref"] == "main"
            assert snapshot["base"]["sha"] == member_test["base"]["sha"][:8]
            assert not snapshot["actions"]
            assert snapshot == (await visitor.get("/api/v1/tests")).json()["items"][0]

    table = (await visitor.get(f"{path}/workers")).json()["workers"]
    detail = (await visitor.get(f"/api/v1/workers/{worker_id}")).json()
    user = (await visitor.get("/api/v1/users/ada")).json()
    assert user["tokens"] == []
    for row in [*table, playing, detail, *user["workers"]]:
        assert row["name"] == "ada · cafe1234"
        assert row["threads"] == 1
        assert row.get("token_label") is None
    assert table[0]["block"]["reason"] == "build_failed"
    assert table[0]["block"]["detail"] is None
    assert detail["blocks"][0]["build_log"] is False
    assert detail["blocks"][0]["test"]["dev_ref"] == sha[:8]
    assert detail["batches"][0]["test"]["dev_ref"] == sha[:8]
    # Base's ref as typed is `main~0`, which the Public view shows as the branch.
    assert detail["batches"][0]["test"]["base_ref"] == snapshot["base"]["ref"] == "main"
    assert all(not detail[key] for key in ("may_disable", "may_enable", "may_retry_all"))
    assert (await visitor.get(f"{path}/workers/{worker_id}/build-log")).status_code == (
        HTTPStatus.UNAUTHORIZED
    )


async def test_the_public_view_shortens_a_datagen_runs_private_revision(
    instance: Instance, private_host: PrivateGitHost, private_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await _register(
        instance, private_host.url("stub-engine.git"), credential=TOKEN, confirm_unverified=True
    )
    await instance.client.patch("/api/v1/engines/stub", json={"datagen_command": DATAGEN_COMMAND})
    await instance.client.patch("/api/v1/instance/settings", json={"public_view": True})
    sha = private_engine.sha("patch")
    created = await instance.client.post(
        "/api/v1/datagen-runs", json={"engine": "stub", "ref": sha, "target_positions": 1}
    )
    assert created.status_code == HTTPStatus.CREATED, created.text
    visitor = await instance.browser()

    shown = (await visitor.get(f"/api/v1/datagen-runs/{created.json()['id']}")).json()

    assert created.json()["revision"]["sha"] == sha
    assert shown["revision"]["ref"] == shown["revision"]["sha"] == sha[:8]


async def test_a_slow_git_host_holds_no_database_connection(
    start_instance: StartInstance,
    one_connection: Database,
    private_host: PrivateGitHost,
    private_engine: StubEngineRepo,
) -> None:
    """The test form looks a Revision up as it is typed, and each fetch may take minutes."""
    statuses: list[int] = []
    async with start_instance(database=one_connection) as instance:
        await instance.create_first_admin()
        url = private_host.url("stub-engine.git")
        await _register(instance, url, credential=TOKEN, confirm_unverified=True)

        async def look_up() -> None:
            response = await instance.client.get(
                "/api/v1/engines/stub/revision", params={"ref": "patch"}
            )
            statuses.append(response.status_code)

        private_host.answering.clear()
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(look_up)
                assert await anyio.to_thread.run_sync(private_host.waiting.wait, 10)
                page = await instance.client.get("/api/v1/me")
                private_host.answering.set()
        finally:
            private_host.answering.set()

    assert page.status_code == HTTPStatus.OK, page.text
    assert statuses == [HTTPStatus.OK]
