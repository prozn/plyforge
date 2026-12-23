"""The read-only Public view through the same REST and SSE interfaces as the SPA."""

from contextlib import AsyncExitStack
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
from test_books import EPD
from test_books import upload as upload_book
from test_networks import WEIGHTS
from test_networks import upload as upload_network

from conftest import PASSWORD, edit_instance_defaults, race
from plyforge.db import Database
from plyforge_protocol import PROTOCOL_VERSION, PROTOCOL_VERSION_HEADER

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, StartInstance


async def test_an_admin_can_open_and_close_the_public_view(instance: Instance) -> None:
    await instance.create_first_admin()
    visitor = await instance.browser()

    assert (await visitor.get("/api/v1/tests")).status_code == HTTPStatus.UNAUTHORIZED
    settings = await instance.client.get("/api/v1/instance/settings")
    assert settings.json()["public_view"] is False
    assert settings.json()["allow_search_engines"] is False

    settings = await instance.client.patch("/api/v1/instance/settings", json={"public_view": True})
    assert settings.json()["public_view"] is True
    assert (await visitor.get("/api/v1/tests")).json()["items"] == []
    await instance.client.patch("/api/v1/instance/settings", json={"public_view": False})
    assert (await visitor.get("/api/v1/tests")).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_closed_instance_denies_anonymous_requests_before_routing(
    instance: Instance,
) -> None:
    """Schema, redirects and invalid requests all get the same 401."""
    for path in (
        "/api/v1/tests/",
        "/api/v1/tests/not-an-id/events",
        "/api/v1/openapi.json",
        "/api/docs",
        "/api/v1/nothing-here",
        "/api/v1/engines/no-such-engine",
    ):
        assert (await instance.client.get(path)).status_code == HTTPStatus.UNAUTHORIZED
    assert (
        await instance.client.post("/api/v1/tests", content=b"{")
    ).status_code == HTTPStatus.UNAUTHORIZED


async def test_public_view_keeps_member_reads_and_writes_private(instance: Instance) -> None:
    """Public access admits only the GETs that have a public response."""
    await instance.create_first_admin()
    await instance.client.patch("/api/v1/instance/settings", json={"public_view": True})
    visitor = await instance.browser()
    for path in (
        "/instance/settings",
        "/instance/defaults/fixed_games",
        "/audit",
        "/me",
        "/tests/1/audit",
        "/tests/1/pgn.gz",
        "/tests/1/clone",
        "/engines/missing/revision?ref=main",
    ):
        assert (await visitor.get(f"/api/v1{path}")).status_code == HTTPStatus.UNAUTHORIZED
    assert (await visitor.head("/api/v1/tests")).status_code == HTTPStatus.UNAUTHORIZED
    request = visitor.build_request("POST", "/api/v1/tests", json={})
    del request.headers["X-Plyforge-CSRF"]
    assert (await visitor.send(request)).status_code == HTTPStatus.UNAUTHORIZED


async def test_pending_accounts_see_the_same_public_view(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.open_registration()
    await instance.client.patch("/api/v1/instance/settings", json={"public_view": True})
    pending = await instance.browser()
    joined = await pending.post("/auth/register", json={"username": "grace", "password": PASSWORD})
    assert joined.status_code == HTTPStatus.CREATED

    visitor = await instance.browser()
    assert (await pending.get("/api/v1/instance/public-view")).json() == {"open_registration": True}
    assert (await pending.get("/api/v1/users")).json() == (
        await visitor.get("/api/v1/users")
    ).json()
    assert (await pending.get("/api/v1/me")).json()["status"] == "pending"
    methods = await pending.get("/api/v1/me/sign-in-methods")
    assert methods.status_code == HTTPStatus.OK
    assert methods.json() == {"password": True, "github": None}
    assert (await pending.post("/api/v1/tests", json={})).status_code == HTTPStatus.FORBIDDEN


async def test_public_streams_share_the_cap_and_release_slots(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=200)
    await instance.client.patch("/api/v1/instance/settings", json={"public_view": True})
    visitor = await instance.browser()
    instance_path = "/api/v1/events"
    test_path = f"/api/v1/tests/{test_id}/events"
    expected_limit = 200

    async with AsyncExitStack() as open_streams:
        for _ in range(expected_limit - 1):
            stream = await open_streams.enter_async_context(
                instance.events(instance_path, browser=visitor)
            )
            assert stream.status == HTTPStatus.OK

        async with instance.events(test_path, browser=visitor) as last:
            assert last.status == HTTPStatus.OK
            for path in (test_path, instance_path):
                async with instance.events(path, browser=visitor) as refused:
                    assert refused.status == HTTPStatus.TOO_MANY_REQUESTS
                    assert refused.problem()["type"] == "public-stream-limit"
            async with instance.events(test_path) as member:
                assert member.status == HTTPStatus.OK

        async with instance.events(instance_path, browser=visitor) as replacement:
            assert replacement.status == HTTPStatus.OK
            await instance.client.patch("/api/v1/instance/settings", json={"public_view": False})
            assert await replacement.ended()
        async with instance.events(test_path, browser=visitor) as closed:
            assert closed.status == HTTPStatus.UNAUTHORIZED


async def test_a_public_stream_opening_as_the_view_closes_is_ended(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """The stream is paused between reading the setting and subscribing."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        test_id = await instance.create_stub_test(stub_engine, games=200)
        await instance.client.patch("/api/v1/instance/settings", json={"public_view": True})
        visitor = await instance.browser()

        # The response completes only once the stream ends.
        with anyio.fail_after(30):
            stream, closed = await race(
                own_database,
                "LOCK TABLE tests",
                lambda: visitor.get(f"/api/v1/tests/{test_id}/events"),
                lambda: instance.client.patch(
                    "/api/v1/instance/settings", json={"public_view": False}
                ),
                at="SELECT tests.id",
            )

    assert closed.status_code == HTTPStatus.OK, closed.text
    assert stream.status_code == HTTPStatus.OK, stream.text


async def test_search_engine_indexing_is_opt_in(
    start_instance: StartInstance, tmp_path: Path
) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text(
        '<!doctype html><meta name="robots" content="noindex" /><main>Plyforge</main>',
        encoding="utf-8",
    )
    async with start_instance(web_dir=tmp_path) as instance:
        visitor = await instance.browser()
        assert "Disallow: /" in (await visitor.get("/robots.txt")).text
        assert 'content="noindex"' in (await visitor.get("/")).text

        await instance.create_first_admin()
        await instance.client.patch(
            "/api/v1/instance/settings",
            json={"public_view": True, "allow_search_engines": True},
        )

        assert (await visitor.get("/robots.txt")).text == "User-agent: *\nAllow: /\n"
        assert 'name="robots"' not in (await visitor.get("/engines")).text


async def test_file_metadata_is_public_but_file_delivery_stays_worker_only(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    book = await upload_book(instance.client, EPD)
    network = await upload_network(instance.client, WEIGHTS)
    assert book.status_code == network.status_code == HTTPStatus.CREATED
    await instance.client.patch("/api/v1/instance/settings", json={"public_view": True})
    visitor = await instance.browser()

    for path, file, size in [
        ("/api/v1/books", book.json(), len(EPD)),
        ("/api/v1/engines/stub/networks", network.json(), len(WEIGHTS)),
    ]:
        sha256 = file["sha256"]
        metadata = await visitor.get(f"{path}/{sha256}")
        assert metadata.status_code == HTTPStatus.OK
        assert metadata.json()["sha256"] == sha256
        assert metadata.json()["size"] == size
        download = await visitor.get(
            f"/worker/files/{sha256}", headers={PROTOCOL_VERSION_HEADER: str(PROTOCOL_VERSION)}
        )
        assert download.status_code == HTTPStatus.UNAUTHORIZED


async def test_engine_defaults_include_values_inherited_from_the_instance(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    throughput = 175
    settings = await edit_instance_defaults(instance.client, "fixed_games", throughput=throughput)
    assert settings.status_code == HTTPStatus.OK
    path = "/api/v1/engines/stub/defaults/fixed_games"
    engine_settings = await instance.client.put(path, json={"tc": "15+0.1"})
    assert engine_settings.status_code == HTTPStatus.OK
    await instance.client.patch("/api/v1/instance/settings", json={"public_view": True})
    visitor = await instance.browser()

    view = await visitor.get(f"{path}/view")
    assert view.status_code == HTTPStatus.OK
    assert view.json()["settings"] == {"tc": "15+0.1"}
    assert view.json()["inherited"]["throughput"] == throughput
    assert (await visitor.get("/api/v1/instance/defaults/fixed_games")).status_code == (
        HTTPStatus.UNAUTHORIZED
    )
