"""The permission matrix: what members, approvers and admins may do, and what an account
awaiting approval may not.

Roles stack: an approver may do all a member may, and an admin all an approver may.
"""

import uuid
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from conftest import PATCH_BENCH, draft

if TYPE_CHECKING:
    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

HIGH = 5
THROUGHPUT = 300
# The throughput the instance's defaults give.
DEFAULT_THROUGHPUT = 100
TEST = {"engine": "stub", "dev_ref": "patch", "base_ref": "main", "tc": "10+0.1", "games": 12}


@dataclass
class Team:
    """The admin ada; the members bob and carol; and the approver vic."""

    admin: httpx2.AsyncClient
    bob: httpx2.AsyncClient
    carol: httpx2.AsyncClient
    vic: httpx2.AsyncClient


@pytest.fixture
async def people(instance: Instance) -> Team:
    """The team, with no Engine registered."""
    await instance.create_first_admin()
    return Team(
        admin=instance.client,
        bob=await instance.join("bob"),
        carol=await instance.join("carol"),
        vic=await instance.join("vic", role="approver"),
    )


@pytest.fixture
async def team(people: Team, instance: Instance, stub_engine: StubEngineRepo) -> Team:
    """The team, once ada registered the stub engine with a `patch` branch."""
    stub_engine.commit(bench=PATCH_BENCH, message="Faster search", branch="patch")
    await instance.register_engine(stub_engine.url)
    return people


async def _create_test(browser: httpx2.AsyncClient, **settings: object) -> int:
    response = await browser.post("/api/v1/tests", json=draft({**TEST, **settings}))
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()["id"]


async def _state(browser: httpx2.AsyncClient, test_id: int) -> str:
    return (await browser.get(f"/api/v1/tests/{test_id}")).json()["state"]


async def _control(browser: httpx2.AsyncClient, test_id: int, action: str) -> httpx2.Response:
    """Take a control action from the test page, as its `actions` name them."""
    if action == "edit":
        # The throughput it has, so the author may make the edit and only control counts.
        return await browser.patch(
            f"/api/v1/tests/{test_id}", json={"throughput": DEFAULT_THROUGHPUT}
        )
    if action == "delete":
        return await browser.delete(f"/api/v1/tests/{test_id}")
    return await browser.post(f"/api/v1/tests/{test_id}/{action}")


@pytest.mark.parametrize("action", ["pause", "resume", "edit", "finish", "cancel", "delete"])
async def test_a_member_cant_control_someone_elses_test(team: Team, action: str) -> None:
    test_id = await _create_test(team.bob)
    if action == "resume":
        await _control(team.bob, test_id, "pause")

    response = await _control(team.carol, test_id, action)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["type"] == "test-forbidden"
    assert await _state(team.bob, test_id) == ("paused" if action == "resume" else "pending")


@pytest.mark.parametrize("who", ["bob", "vic", "admin"])
async def test_the_author_and_approvers_control_a_test(team: Team, who: str) -> None:
    test_id = await _create_test(team.bob)
    browser = getattr(team, who)

    for action in ["pause", "resume", "edit", "finish", "delete"]:
        response = await _control(browser, test_id, action)
        assert response.status_code < HTTPStatus.BAD_REQUEST, (action, response.text)


async def test_a_member_cant_create_a_test_with_a_priority(team: Team) -> None:
    response = await team.bob.post("/api/v1/tests", json=draft({**TEST, "priority": HIGH}))

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["type"] == "priority-forbidden"
    # Located at the Override, so the form shows it beside Priority.
    assert [e["loc"] for e in response.json()["errors"]] == [["body", "overrides", "priority"]]
    # The default priority is no choice.
    await _create_test(team.bob, priority=0)


async def test_an_approver_creates_a_test_with_a_priority(team: Team) -> None:
    test_id = await _create_test(team.vic, priority=HIGH)

    assert (await team.vic.get(f"/api/v1/tests/{test_id}")).json()["priority"] == HIGH


@pytest.mark.parametrize("endpoint", ["/api/v1/tests/preview", "/api/v1/tests"])
async def test_a_member_cant_give_a_draft_a_throughput(team: Team, endpoint: str) -> None:
    response = await team.bob.post(endpoint, json=draft({**TEST, "throughput": THROUGHPUT}))
    # The throughput the defaults give is no choice.
    inherited = await team.bob.post(
        endpoint, json=draft({**TEST, "throughput": DEFAULT_THROUGHPUT})
    )

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["type"] == "throughput-forbidden"
    assert [e["loc"] for e in response.json()["errors"]] == [["body", "overrides", "throughput"]]
    assert inherited.status_code < HTTPStatus.BAD_REQUEST, inherited.text


@pytest.mark.parametrize("who", ["vic", "admin"])
async def test_approvers_and_admins_give_a_test_a_throughput(team: Team, who: str) -> None:
    browser = getattr(team, who)
    preview = await browser.post(
        "/api/v1/tests/preview", json=draft({**TEST, "throughput": THROUGHPUT})
    )
    test_id = await _create_test(browser, throughput=THROUGHPUT)

    assert preview.json()["settings"]["throughput"] == THROUGHPUT
    # Everyone who sees the test sees its throughput.
    assert (await team.carol.get(f"/api/v1/tests/{test_id}")).json()["throughput"] == THROUGHPUT


async def test_a_member_edits_neither_their_tests_priority_nor_its_throughput(team: Team) -> None:
    test_id = await _create_test(team.bob)
    path = f"/api/v1/tests/{test_id}"

    # Even the priority it has: members see priority read-only.
    refused = [await team.bob.patch(path, json={"priority": priority}) for priority in (HIGH, 0)]
    throughput = await team.bob.patch(path, json={"throughput": THROUGHPUT})
    # The throughput it has, sent back with the form, is no change.
    kept = await team.bob.patch(path, json={"throughput": DEFAULT_THROUGHPUT})

    assert {r.json()["type"] for r in refused} == {"priority-forbidden"}
    assert throughput.status_code == HTTPStatus.FORBIDDEN
    assert throughput.json()["type"] == "throughput-forbidden"
    assert [e["loc"] for e in throughput.json()["errors"]] == [["body", "throughput"]]
    assert kept.status_code == HTTPStatus.OK, kept.text
    assert (await team.bob.get(path)).json()["throughput"] == DEFAULT_THROUGHPUT


@pytest.mark.parametrize("who", ["vic", "admin"])
async def test_approvers_and_admins_edit_anyones_throughput(team: Team, who: str) -> None:
    test_id = await _create_test(team.bob)

    response = await getattr(team, who).patch(
        f"/api/v1/tests/{test_id}", json={"throughput": THROUGHPUT}
    )

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json()["throughput"] == THROUGHPUT


async def test_an_approver_edits_anyones_priority(team: Team) -> None:
    test_id = await _create_test(team.bob)

    response = await team.vic.patch(f"/api/v1/tests/{test_id}", json={"priority": HIGH})

    assert response.json()["priority"] == HIGH


async def test_a_test_lists_the_actions_its_state_allows(team: Team) -> None:
    test_id = await _create_test(team.bob)
    pending = await team.carol.get(f"/api/v1/tests/{test_id}")
    paused = await _control(team.bob, test_id, "pause")
    finished = await _control(team.bob, test_id, "finish")

    assert pending.json()["actions"] == ["pause", "edit", "finish", "cancel", "delete"]
    assert paused.json()["actions"] == ["resume", "edit", "finish", "cancel", "delete"]
    assert finished.json()["actions"] == ["delete"]


@pytest.mark.parametrize(("who", "allowed"), [("bob", True), ("vic", True), ("carol", False)])
async def test_retry_is_open_to_the_author_and_approvers(
    team: Team, who: str, *, allowed: bool
) -> None:
    test_id = await _create_test(team.bob)

    # No worker is Blocked, so whoever passes the permission check finds no Block.
    response = await getattr(team, who).post(
        f"/api/v1/tests/{test_id}/workers/{uuid.uuid4()}/retry"
    )

    assert response.json()["type"] == ("block-not-found" if allowed else "retry-forbidden")


async def test_retry_is_open_to_the_engines_owners(team: Team, stub_engine: StubEngineRepo) -> None:
    created = await team.carol.post(
        "/api/v1/engines", json={"name": "Carols", "repo_url": stub_engine.url, "build_dir": "src"}
    )
    assert created.json()["owners"] == ["carol"]
    test_id = await _create_test(team.bob, engine="carols")

    response = await team.carol.post(f"/api/v1/tests/{test_id}/workers/{uuid.uuid4()}/retry")

    assert response.json()["type"] == "block-not-found"


@pytest.mark.parametrize(("who", "status"), [("bob", 403), ("vic", 403), ("admin", 404)])
async def test_only_admins_pin_workers(people: Team, who: str, status: int) -> None:
    # No such worker, so an admin, past the permission check, finds none.
    response = await getattr(people, who).put(
        f"/api/v1/workers/{uuid.uuid4()}/pins", json={"engines": ["stub"]}
    )

    assert response.status_code == status


ADMIN_ONLY = [
    ("GET", "/api/v1/invites", None),
    ("POST", "/api/v1/invites", {"role": "member"}),
    ("DELETE", "/api/v1/invites/1", None),
    ("PATCH", "/api/v1/users/carol", {"role": "approver"}),
    ("DELETE", "/api/v1/users/carol", None),
    ("POST", "/api/v1/users/carol/password-reset", None),
    ("GET", "/api/v1/instance/settings", None),
    ("PATCH", "/api/v1/instance/settings", {"open_registration": True}),
]


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ONLY)
async def test_only_admins_manage_people_and_settings(
    people: Team, method: str, path: str, body: dict | None
) -> None:
    """Refused to vic, so to every member too: roles stack."""
    response = await people.vic.request(method, path, json=body)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["type"] == "admin-only"


async def test_an_account_awaiting_approval_may_only_wait(instance: Instance, team: Team) -> None:
    await team.admin.patch("/api/v1/instance/settings", json={"open_registration": True})
    pending = await instance.browser()
    await pending.post("/auth/register", json={"username": "pat", "password": "correct horse"})

    refused = [
        await pending.get("/api/v1/tests"),
        await pending.get("/api/v1/engines"),
        await pending.get("/api/v1/users"),
        await pending.get("/api/v1/workers/eligibility", params={"engine": "stub"}),
        await pending.get("/api/v1/worker-tokens"),
        await pending.post("/api/v1/worker-tokens", json={"label": "home"}),
        await pending.post("/api/v1/tests", json=draft(TEST)),
    ]

    test_id = await _create_test(team.bob)
    async with (
        instance.events("/api/v1/events", browser=pending) as every_test,
        instance.events(f"/api/v1/tests/{test_id}/events", browser=pending) as one_test,
    ):
        streams = [every_test, one_test]

    assert {r.status_code for r in refused} == {HTTPStatus.FORBIDDEN}
    assert {r.json()["type"] for r in refused} == {"awaiting-approval"}
    assert {s.status for s in streams} == {HTTPStatus.FORBIDDEN}
    assert {s.problem()["type"] for s in streams} == {"awaiting-approval"}
    assert (await pending.get("/api/v1/me")).status_code == HTTPStatus.OK


async def test_members_list_only_their_own_worker_tokens(people: Team) -> None:
    await people.bob.post("/api/v1/worker-tokens", json={"label": "bob's box"})
    await people.carol.post("/api/v1/worker-tokens", json={"label": "carol's box"})

    for browser, label in ((people.bob, "bob's box"), (people.carol, "carol's box")):
        listed = (await browser.get("/api/v1/worker-tokens")).json()["items"]
        assert [token["label"] for token in listed] == [label]
