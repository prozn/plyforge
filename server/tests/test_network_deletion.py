"""Deleting Networks: refused while a live test, its Engine's default or a Preset uses
them, and undone by uploading the same file again, which restores the same Network. The
file goes unless a live Network of another Engine has it too."""

import hashlib
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from test_networks import networks_path, upload

from conftest import draft, race, raw_worker
from plyforge.db import Database

if TYPE_CHECKING:
    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartInstance

pytestmark = pytest.mark.anyio

MAIN = b"main weights"
MAIN_SHA = hashlib.sha256(MAIN).hexdigest()


async def _delete(
    browser: httpx2.AsyncClient, sha256: str = MAIN_SHA, engine: str = "stub"
) -> httpx2.Response:
    return await browser.delete(f"{networks_path(engine)}/{sha256}")


async def _audit(instance: Instance) -> list[dict]:
    return (await instance.client.get("/api/v1/audit")).json()["items"]


async def test_an_owner_deletes_a_network_whose_row_stays_and_whose_file_goes(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    owner = await instance.join("bea")
    registered = await owner.post(
        "/api/v1/engines", json={"name": "Stub", "repo_url": stub_engine.url, "build_dir": "src"}
    )
    assert registered.status_code == HTTPStatus.CREATED, registered.text
    added = (await upload(owner, MAIN, name="Main")).json()
    instance.clock.advance(timedelta(hours=1))

    response = await _delete(owner)

    assert response.status_code == HTTPStatus.OK, response.text
    deleted = {
        **added,
        "state": "deleted",
        "deleted_by": "bea",
        "deleted_at": "2026-01-01T13:00:00Z",
    }
    assert response.json() == deleted
    assert not instance.networks_dir.joinpath(MAIN_SHA).exists()
    # Old tests still show what they used, so the Network stays listed, apart.
    listed = (await owner.get(networks_path(), params={"deleted": "true"})).json()
    assert listed["items"] == [deleted]
    entry = (await _audit(instance))[0]
    assert (entry["action"], entry["actor"]) == ("network.deleted", "bea")
    assert (entry["subject_type"], entry["subject_label"]) == ("network", "Main")
    assert entry["details"] == {"engine": "stub", "state": {"from": "live", "to": "deleted"}}


async def test_approvers_delete_a_network_of_an_engine_they_do_not_own(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """An approver stands for admins too: roles stack, and both pass the same check."""
    await instance.create_first_admin()
    owner = await instance.join("bea")
    await owner.post(
        "/api/v1/engines", json={"name": "Stub", "repo_url": stub_engine.url, "build_dir": "src"}
    )
    await upload(owner, MAIN, name="Main")
    deleter = await instance.join("dee", role="approver")

    response = await _delete(deleter)

    assert response.status_code == HTTPStatus.OK, response.text
    assert (response.json()["state"], response.json()["deleted_by"]) == ("deleted", "dee")


async def test_another_member_may_not_delete_an_engines_network(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await upload(instance.client, MAIN, name="Main")
    member = await instance.join("bea")

    response = await _delete(member)

    assert response.status_code == HTTPStatus.FORBIDDEN, response.text
    assert response.json()["type"] == "engine-forbidden"
    assert instance.networks_dir.joinpath(MAIN_SHA).exists()
    assert (await _network(instance))["state"] == "live"


async def test_deleting_a_network_the_engine_does_not_have_is_not_found(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await instance.register_engine(stub_engine.url, name="Other")
    await upload(instance.client, MAIN, engine="other", name="Main")

    response = await _delete(instance.client)

    assert response.status_code == HTTPStatus.NOT_FOUND, response.text
    assert response.json()["type"] == "network-not-found"


async def _two_engines(instance: Instance, stub_engine: StubEngineRepo) -> None:
    """The stub engine, with Main, and Other, an Engine of the same repository."""
    await instance.register_stub_engine(stub_engine)
    await instance.register_engine(stub_engine.url, name="Other")
    added = await upload(instance.client, MAIN, name="Main")
    assert added.status_code == HTTPStatus.CREATED, added.text


async def _stub_with_main(instance: Instance, stub_engine: StubEngineRepo) -> None:
    """The stub engine, with Main."""
    await instance.register_stub_engine(stub_engine)
    added = await upload(instance.client, MAIN, name="Main")
    assert added.status_code == HTTPStatus.CREATED, added.text


async def _network_test(instance: Instance, side: str, title: str = "") -> int:
    """A Fixed-games test whose `side` plays the stub with Main and whose other side plays
    Other; returns its ID."""
    engines = {"engine": "stub", "base_engine": "other"}
    if side == "base":
        engines = {"engine": "other", "base_engine": "stub"}
    response = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {
                **engines,
                "dev_ref": "patch",
                "base_ref": "main",
                "games": 20,
                "title": title,
                f"{side}_network": MAIN_SHA,
            }
        ),
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()["id"]


async def _act(instance: Instance, test_id: int, action: str) -> None:
    response = await instance.client.post(f"/api/v1/tests/{test_id}/{action}")
    assert response.status_code == HTTPStatus.OK, response.text


async def _network(instance: Instance, engine: str = "stub") -> dict:
    [network] = (await instance.client.get(networks_path(engine))).json()["items"]
    return network


@pytest.mark.parametrize("state", ["pending", "running", "paused"])
@pytest.mark.parametrize("side", ["dev", "base"])
async def test_a_network_a_live_test_plays_on_either_side_may_not_be_deleted(
    instance: Instance, stub_engine: StubEngineRepo, side: str, state: str
) -> None:
    await _two_engines(instance, stub_engine)
    test_id = await _network_test(instance, side, title="Bigger net")
    if state == "paused":
        await _act(instance, test_id, "pause")
    if state == "running":
        token = (await instance.new_worker_token())["token"]
        async with raw_worker(instance, token, threads=1) as worker:
            assert await worker.request_batch() is not None
            response = await _delete(instance.client)
    else:
        response = await _delete(instance.client)

    assert response.status_code == HTTPStatus.CONFLICT, response.text
    problem = response.json()
    assert problem["type"] == "network-in-use"
    assert problem["detail"] == f"Main is used by test {test_id}. Stop it first."
    assert instance.networks_dir.joinpath(MAIN_SHA).exists()
    network = await _network(instance)
    assert network["state"] == "live"
    assert network["in_use_by"] == [
        {"id": test_id, "title": "Bigger net", "state": state, "sides": [side]}
    ]
    assert "network.deleted" not in [entry["action"] for entry in await _audit(instance)]


async def test_a_network_only_ended_tests_played_may_be_deleted_and_they_keep_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Cancelled stands for both ends: a finished test lets the Network go too."""
    await _two_engines(instance, stub_engine)
    test_id = await _network_test(instance, "dev")
    await _act(instance, test_id, "cancel")

    response = await _delete(instance.client)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json()["in_use_by"] == []
    shown = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert shown["dev_network"] == {"sha256": MAIN_SHA, "name": "Main"}


async def _make_default(instance: Instance, sha256: str | None, engine: str = "stub") -> None:
    response = await instance.client.put(
        f"/api/v1/engines/{engine}/default-network", json={"sha256": sha256}
    )
    assert response.status_code == HTTPStatus.OK, response.text


async def _preset(instance: Instance, name: str, network: str | None) -> None:
    response = await instance.client.post(
        "/api/v1/engines/stub/presets", json={"name": name, "settings": {"network": network}}
    )
    assert response.status_code == HTTPStatus.CREATED, response.text


@pytest.mark.parametrize("where", ["default", "preset"])
async def test_a_network_its_engines_default_or_a_preset_names_may_not_be_deleted(
    instance: Instance, stub_engine: StubEngineRepo, where: str
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await upload(instance.client, MAIN, name="Main")
    if where == "default":
        await _make_default(instance, MAIN_SHA)
        detail = "Main is Stub's default Network. Choose another default first."
    else:
        await _preset(instance, "Fast", MAIN_SHA)
        detail = "Main is the Network in Preset Fast. Choose another Network there first."

    response = await _delete(instance.client)

    assert response.status_code == HTTPStatus.CONFLICT, response.text
    assert (response.json()["type"], response.json()["detail"]) == ("network-in-use", detail)
    network = await _network(instance)
    assert network["state"] == "live"
    assert (network["is_default"], network["presets"]) == (
        where == "default",
        ["Fast"] if where == "preset" else [],
    )
    assert instance.networks_dir.joinpath(MAIN_SHA).exists()


async def _archive(instance: Instance, engine: str = "stub") -> None:
    response = await instance.client.post(f"/api/v1/engines/{engine}/archive")
    assert response.status_code == HTTPStatus.OK, response.text


async def test_an_archived_engines_default_network_named_by_a_preset_may_be_deleted(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """An archived Engine starts no tests, so neither its default nor its Presets use the
    Network; and they can't be changed while it is archived."""
    await instance.create_first_admin()
    owner = await instance.join("bea")
    await owner.post(
        "/api/v1/engines", json={"name": "Stub", "repo_url": stub_engine.url, "build_dir": "src"}
    )
    await upload(owner, MAIN, name="Main")
    await _make_default(instance, MAIN_SHA)
    await _preset(instance, "Fast", MAIN_SHA)
    await _archive(instance)

    response = await _delete(owner)

    assert response.status_code == HTTPStatus.OK, response.text
    assert (response.json()["state"], response.json()["is_default"]) == ("deleted", False)
    assert not instance.networks_dir.joinpath(MAIN_SHA).exists()
    entry = (await _audit(instance))[0]
    assert (entry["action"], entry["actor"]) == ("network.deleted", "bea")
    assert entry["details"] == {
        "engine": "stub",
        "state": {"from": "live", "to": "deleted"},
        "is_default": {"from": True, "to": False},
    }


async def test_a_network_a_live_test_plays_may_not_be_deleted_though_its_engine_is_archived(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Archiving leaves the Engine's live tests running, so they still need the file."""
    await _two_engines(instance, stub_engine)
    test_id = await _network_test(instance, "dev")
    await _make_default(instance, MAIN_SHA)
    await _archive(instance)

    response = await _delete(instance.client)

    assert response.status_code == HTTPStatus.CONFLICT, response.text
    # Only the test: the archived Engine's default no longer counts.
    assert response.json()["detail"] == f"Main is used by test {test_id}. Stop it first."
    assert instance.networks_dir.joinpath(MAIN_SHA).exists()


async def test_any_member_reads_a_network_afresh_with_what_uses_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """What the Networks table checks before Delete, as its list may be out of date."""
    await _stub_with_main(instance, stub_engine)
    await _make_default(instance, MAIN_SHA)
    member = await instance.join("bea")

    found = await member.get(f"{networks_path()}/{MAIN_SHA}")
    missing = await member.get(f"{networks_path()}/{'0' * 64}")

    assert found.status_code == HTTPStatus.OK, found.text
    assert found.json() == await _network(instance)
    assert (found.json()["name"], found.json()["is_default"]) == ("Main", True)
    assert missing.status_code == HTTPStatus.NOT_FOUND, missing.text
    assert missing.json()["type"] == "network-not-found"


async def test_a_network_used_by_tests_the_default_and_presets_lists_them_all(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await _two_engines(instance, stub_engine)
    first = await _network_test(instance, "dev")
    second = await _network_test(instance, "base")
    await _make_default(instance, MAIN_SHA)
    await _preset(instance, "Slow", MAIN_SHA)
    await _preset(instance, "Fast", MAIN_SHA)
    await _preset(instance, "Unrelated", None)

    response = await _delete(instance.client)

    assert response.json()["detail"] == (
        f"Main is used by tests {first} and {second}, is Stub's default Network and is the "
        "Network in Presets Fast and Slow. Stop them, choose another default and choose "
        "another Network there first."
    )
    network = await _network(instance)
    assert [(test["id"], test["sides"]) for test in network["in_use_by"]] == [
        (first, ["dev"]),
        (second, ["base"]),
    ]
    assert network["presets"] == ["Fast", "Slow"]


async def test_a_network_no_longer_the_default_or_in_a_preset_may_be_deleted(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await upload(instance.client, MAIN, name="Main")
    await _make_default(instance, MAIN_SHA)
    await _make_default(instance, None)
    await _preset(instance, "Fast", MAIN_SHA)
    edited = await instance.client.patch("/api/v1/engines/stub/presets/Fast", json={"settings": {}})
    assert edited.status_code == HTTPStatus.OK, edited.text

    response = await _delete(instance.client)

    assert response.status_code == HTTPStatus.OK, response.text
    assert (response.json()["is_default"], response.json()["presets"]) == (False, [])


async def test_a_file_another_engines_live_network_has_stays_until_that_one_goes_too(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await instance.register_engine(stub_engine.url, name="Other")
    await upload(instance.client, MAIN, name="Main")
    await upload(instance.client, MAIN, engine="other", name="Shared")

    first = await _delete(instance.client)

    assert first.status_code == HTTPStatus.OK, first.text
    assert instance.networks_dir.joinpath(MAIN_SHA).read_bytes() == MAIN
    assert (await _network(instance, "other"))["state"] == "live"

    second = await _delete(instance.client, engine="other")

    assert second.status_code == HTTPStatus.OK, second.text
    assert not instance.networks_dir.joinpath(MAIN_SHA).exists()


async def test_uploading_a_deleted_networks_file_again_restores_the_same_network(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await _two_engines(instance, stub_engine)
    test_id = await _network_test(instance, "dev")
    await _act(instance, test_id, "finish")
    added = await _network(instance)
    assert (await _delete(instance.client)).status_code == HTTPStatus.OK
    owner = await instance.join("bea", role="approver")

    again = await upload(owner, MAIN, name="Renamed", filename="again.nnue")

    assert again.status_code == HTTPStatus.OK, again.text
    assert again.json() == added
    assert instance.networks_dir.joinpath(MAIN_SHA).read_bytes() == MAIN
    assert (await instance.client.get(networks_path())).json()["items"] == [added]
    entries = [
        (entry["action"], entry["actor"], entry["details"].get("state"))
        for entry in await _audit(instance)
        if entry["subject_type"] == "network"
    ]
    assert entries == [
        ("network.restored", "bea", {"from": "deleted", "to": "live"}),
        ("network.deleted", "ada", {"from": "live", "to": "deleted"}),
        ("network.created", "ada", None),
    ]
    # The finished test still shows the Network it played, and new tests may choose it.
    shown = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert shown["dev_network"] == {"sha256": MAIN_SHA, "name": "Main"}
    await _network_test(instance, "dev")


async def test_deleting_a_deleted_network_changes_nothing_but_removes_a_file_left_behind(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await upload(instance.client, MAIN, name="Main")
    first = (await _delete(instance.client)).json()
    # The file stayed on disk, as when removing it failed after the deletion was kept.
    instance.networks_dir.joinpath(MAIN_SHA).write_bytes(MAIN)
    instance.clock.advance(timedelta(hours=1))

    again = await _delete(instance.client)

    assert again.status_code == HTTPStatus.OK, again.text
    assert again.json() == first
    assert not instance.networks_dir.joinpath(MAIN_SHA).exists()
    actions = [entry["action"] for entry in await _audit(instance)]
    assert actions.count("network.deleted") == 1


async def test_a_network_chosen_by_a_test_being_created_is_not_deleted_under_it(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await _stub_with_main(instance, stub_engine)
        new_test = draft(
            {"dev_ref": "patch", "base_ref": "main", "games": 20, "dev_network": MAIN_SHA}
        )

        # Checking the Network waits for its Engine's row first, ahead of the deletion.
        created, deleted = await race(
            own_database,
            "SELECT 1 FROM engines FOR UPDATE",
            lambda: instance.client.post("/api/v1/tests", json=new_test),
            lambda: _delete(instance.client),
            at="SELECT engines.id FROM engines",
        )

        assert created.status_code == HTTPStatus.CREATED, created.text
        assert deleted.status_code == HTTPStatus.CONFLICT, deleted.text
        network = await _network(instance)
        users = [test["id"] for test in network["in_use_by"]]
        assert (network["state"], users) == ("live", [created.json()["id"]])
        assert instance.networks_dir.joinpath(MAIN_SHA).exists()


async def test_a_test_created_while_its_network_is_deleted_is_refused(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await _stub_with_main(instance, stub_engine)
        new_test = draft(
            {"dev_ref": "patch", "base_ref": "main", "games": 20, "dev_network": MAIN_SHA}
        )

        # Recording who deleted the Network waits for their row, while the deletion holds
        # the Engine's row and the Network's, so the test, checking it meanwhile, finds
        # it deleted.
        deleted, created = await race(
            own_database,
            "SELECT 1 FROM users FOR UPDATE",
            lambda: _delete(instance.client),
            lambda: instance.client.post("/api/v1/tests", json=new_test),
            at="INSERT INTO audit_entries",
        )

        assert deleted.status_code == HTTPStatus.OK, deleted.text
        assert created.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, created.text
        assert [e["type"] for e in created.json()["errors"]] == ["network_deleted"]


async def test_a_network_a_preset_is_being_saved_with_is_not_deleted_under_it(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        await instance.register_engine(stub_engine.url)
        await upload(instance.client, MAIN, name="Main")
        preset = {"name": "Fast", "settings": {"network": MAIN_SHA}}

        # Saving the Preset locks its Engine's row first, ahead of the deletion.
        saved, deleted = await race(
            own_database,
            "SELECT 1 FROM engines FOR UPDATE",
            lambda: instance.client.post("/api/v1/engines/stub/presets", json=preset),
            lambda: _delete(instance.client),
            at="SELECT engines.id, engines.slug",
        )

        assert saved.status_code == HTTPStatus.CREATED, saved.text
        assert deleted.status_code == HTTPStatus.CONFLICT, deleted.text
        network = await _network(instance)
        assert (network["state"], network["presets"]) == ("live", ["Fast"])
