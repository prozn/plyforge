"""The datagen permission: an admin grants it to a member, or puts it in an Invite, and
approvers and admins always have it. Without it nobody creates a Datagen run."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2
import pytest
from test_datagen_runs import RUNS, create_run, datagen, run_body

from conftest import PASSWORD

if TYPE_CHECKING:
    from conftest import Instance

__all__ = ["datagen"]  # the fixture


async def permit(instance: Instance, username: str, *, granted: bool) -> dict:
    """Grant or revoke the permission as the signed-in admin; returns the account."""
    response = await instance.client.patch(
        f"/api/v1/users/{username}", json={"datagen_permission": granted}
    )
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def refusal(browser: httpx2.AsyncClient, **settings: object) -> str:
    """The kind of problem creating a run meets."""
    response = await browser.post(RUNS, json=run_body(**settings))
    assert response.status_code == HTTPStatus.FORBIDDEN, response.text
    return response.json()["type"]


async def test_a_member_creates_runs_only_while_granted_the_permission(datagen: Instance) -> None:
    bob = await datagen.join("bob")

    before = await refusal(bob)
    granted = await permit(datagen, "bob", granted=True)
    run = await create_run(bob)
    revoked = await permit(datagen, "bob", granted=False)
    after = await refusal(bob)
    # The run is still its author's to control.
    paused = await bob.post(f"{RUNS}/{run['id']}/pause")

    assert (before, after) == ("datagen-permission-required",) * 2
    assert (granted["datagen_permission"], revoked["datagen_permission"]) == (True, False)
    assert run["author"] == "bob"
    assert paused.status_code == HTTPStatus.OK, paused.text


@pytest.mark.parametrize("role", ["approver", "admin"])
async def test_approvers_and_admins_need_no_grant(datagen: Instance, role: str) -> None:
    vic = await datagen.join("vic", role=role)
    await permit(datagen, "vic", granted=False)

    assert (await create_run(vic))["author"] == "vic"


async def test_an_invite_carries_the_permission(datagen: Instance) -> None:
    created = await datagen.client.post("/api/v1/invites", json={"datagen_permission": True})
    [listed] = (await datagen.client.get("/api/v1/invites")).json()["items"]
    browser = await datagen.browser()
    token = httpx2.URL(created.json()["link"]).params["invite"]

    joined = await browser.post(
        "/auth/register", json={"username": "grace", "password": PASSWORD, "invite": token}
    )

    assert listed["datagen_permission"] is True
    assert joined.json() == {
        "username": "grace",
        "role": "member",
        "status": "active",
        "datagen_permission": True,
    }
    assert (await create_run(browser))["author"] == "grace"


@pytest.mark.parametrize(("setting", "value"), [("priority", 5), ("throughput", 200)])
async def test_the_permission_leaves_the_scheduling_to_approvers(
    datagen: Instance, setting: str, value: int
) -> None:
    bob = await datagen.join("bob")
    await permit(datagen, "bob", granted=True)

    assert await refusal(bob, **{setting: value}) == f"{setting}-forbidden"
    # The defaults are no choice.
    await create_run(bob, priority=0, throughput=100)


async def test_the_log_records_grants_and_revocations(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.invite(datagen_permission=True)
    await instance.join("bob")
    await permit(instance, "bob", granted=True)
    # Granting it again changes nothing, so the log says nothing.
    await permit(instance, "bob", granted=True)
    await permit(instance, "bob", granted=False)

    log = (await instance.client.get("/api/v1/audit", params={"subject_type": "user"})).json()
    invites = (await instance.client.get("/api/v1/audit", params={"subject_type": "invite"})).json()

    assert [(e["action"], e["actor"], e["subject_label"]) for e in log["items"][:3]] == [
        ("user.datagen_revoked", "ada", "bob"),
        ("user.datagen_granted", "ada", "bob"),
        ("user.registered", "bob", "bob"),
    ]
    assert [e["details"]["datagen_permission"] for e in invites["items"]] == [False, True]
