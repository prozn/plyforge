"""Adding Networks: uploads to an Engine, stored exactly as they came, by content hash."""

import gzip
import hashlib
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from conftest import CSRF
from plyforge.db import Database
from plyforge.file_store import MB

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncConnection
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartInstance

pytestmark = pytest.mark.anyio

# Not a real Network: the instance keeps any file as it came, without parsing it. It
# looks gzipped, so a Network that was decompressed would not match.
WEIGHTS = gzip.compress(b"weights " * 1000)


def networks_path(engine: str = "stub") -> str:
    return f"/api/v1/engines/{engine}/networks"


async def upload(
    browser: httpx2.AsyncClient,
    content: bytes,
    engine: str = "stub",
    filename: str = "nn.bin",
    **fields: object,
) -> httpx2.Response:
    params = {"name": "Main net", "filename": filename, **fields}
    return await browser.post(
        networks_path(engine),
        params={key: str(value) for key, value in params.items()},
        content=content,
    )


async def test_an_owner_uploads_a_network_which_is_stored_as_it_came(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    owner = await instance.join("bea")
    registered = await owner.post(
        "/api/v1/engines", json={"name": "Stub", "repo_url": stub_engine.url, "build_dir": "src"}
    )
    assert registered.status_code == HTTPStatus.CREATED, registered.text

    response = await upload(owner, WEIGHTS, name="Big net", filename="big.nnue")

    assert response.status_code == HTTPStatus.CREATED, response.text
    sha256 = hashlib.sha256(WEIGHTS).hexdigest()
    assert response.json() == {
        "sha256": sha256,
        "state": "live",
        "name": "Big net",
        "size": len(WEIGHTS),
        "filename": "big.nnue",
        "added_by": "bea",
        "added_at": "2026-01-01T12:00:00Z",
        "deleted_by": None,
        "deleted_at": None,
    }
    assert instance.networks_dir.joinpath(sha256).read_bytes() == WEIGHTS


# The cap on a Network a new instance starts with.
DEFAULT_CAP_MB = 512


def stored(instance: Instance) -> list[str]:
    """The files in the Network store, staging included."""
    return sorted(
        str(path.relative_to(instance.networks_dir))
        for path in instance.networks_dir.rglob("*")
        if path.is_file()
    )


# How many MB `counted_body` sends unless told otherwise.
BODY_MB = 8


async def counted_body(sent: list[int], chunks: int = BODY_MB) -> AsyncIterator[bytes]:
    """A body of `chunks` MB that notes each chunk the instance reads."""
    for _ in range(chunks):
        sent.append(MB)
        yield b"\0" * MB


async def test_approvers_may_upload_to_an_engine_they_do_not_own(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    approver = await instance.join("cyd", role="approver")

    response = await upload(approver, WEIGHTS)

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert response.json()["added_by"] == "cyd"


@pytest.mark.parametrize(
    ("caller", "status", "problem"),
    [
        ("signed out", HTTPStatus.UNAUTHORIZED, None),
        ("read-only token", HTTPStatus.FORBIDDEN, None),
        ("another member", HTTPStatus.FORBIDDEN, "engine-forbidden"),
        ("owner of an archived engine", HTTPStatus.CONFLICT, "engine-archived"),
    ],
)
async def test_an_upload_is_refused_before_its_body_is_read_unless_the_caller_may_add_one(
    instance: Instance,
    stub_engine: StubEngineRepo,
    caller: str,
    status: HTTPStatus,
    problem: str | None,
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    browser = instance.client
    if caller == "signed out":
        browser = await instance.browser()
    elif caller == "read-only token":
        browser = await instance.browser()
        token = await instance.client.post(
            "/api/v1/api-tokens", json={"label": "ci", "scope": "read"}
        )
        browser.headers["Authorization"] = f"Bearer {token.json()['token']}"
    elif caller == "another member":
        browser = await instance.join("bea")
    else:
        await instance.client.post("/api/v1/engines/stub/archive")
    sent: list[int] = []

    response = await browser.post(
        networks_path(), params={"name": "Main net"}, content=counted_body(sent)
    )

    assert response.status_code == status, response.text
    if problem is not None:
        assert response.json()["type"] == problem
    assert sent == []
    assert stored(instance) == []


async def test_an_engine_archived_while_a_network_arrives_refuses_it(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """The upload is checked again once its body has come, and is refused then."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        await instance.register_engine(stub_engine.url)
        arrived = anyio.Event()
        archived = anyio.Event()

        async def slow_body() -> AsyncIterator[bytes]:
            yield WEIGHTS[:20]
            arrived.set()
            await archived.wait()
            yield WEIGHTS[20:]

        uploaded: list[httpx2.Response] = []

        async def add() -> None:
            uploaded.append(
                await instance.client.post(
                    networks_path(), params={"name": "Main net"}, content=slow_body()
                )
            )

        with anyio.fail_after(10):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(add)
                await arrived.wait()
                try:
                    await instance.client.post("/api/v1/engines/stub/archive")
                finally:
                    archived.set()

        assert uploaded[0].status_code == HTTPStatus.CONFLICT, uploaded[0].text
        assert uploaded[0].json()["type"] == "engine-archived"
        assert stored(instance) == []


async def test_networks_are_capped_at_512_mb_by_default_which_admins_may_change(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    settings = await instance.client.get("/api/v1/instance/settings")
    assert settings.json()["max_network_mb"] == DEFAULT_CAP_MB

    changed = await instance.client.patch("/api/v1/instance/settings", json={"max_network_mb": 1})

    assert changed.json()["max_network_mb"] == 1
    log = (await instance.client.get("/api/v1/audit")).json()["items"]
    assert log[0]["details"] == {"max_network_mb": {"from": DEFAULT_CAP_MB, "to": 1}}


async def test_an_upload_declared_larger_than_the_cap_is_refused_before_its_body_is_read(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await instance.client.patch("/api/v1/instance/settings", json={"max_network_mb": 1})
    sent: list[int] = []

    response = await instance.client.post(
        networks_path(),
        params={"name": "Main net"},
        headers={"Content-Length": str(MB + 1)},
        content=counted_body(sent),
    )

    assert response.status_code == HTTPStatus.CONTENT_TOO_LARGE, response.text
    assert response.json()["type"] == "network-too-large"
    assert sent == []


async def test_a_network_is_refused_once_it_streams_past_the_cap_and_may_be_exactly_the_cap(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await instance.client.patch("/api/v1/instance/settings", json={"max_network_mb": 1})
    sent: list[int] = []

    # No declared size, so the instance counts as the body arrives.
    response = await instance.client.post(
        networks_path(), params={"name": "Main net"}, content=counted_body(sent)
    )

    assert response.status_code == HTTPStatus.CONTENT_TOO_LARGE, response.text
    assert response.json()["type"] == "network-too-large"
    # It stopped reading before the end.
    assert len(sent) < BODY_MB
    assert stored(instance) == []
    exactly = await upload(instance.client, b"\0" * MB)
    assert exactly.status_code == HTTPStatus.CREATED, exactly.text
    assert exactly.json()["size"] == MB


async def test_a_network_name_is_unique_within_its_engine_in_any_case(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await instance.register_engine(stub_engine.url, name="Other")
    await upload(instance.client, WEIGHTS, name="Main net")

    taken = await upload(instance.client, b"other weights", name=" main NET ")
    elsewhere = await upload(instance.client, b"other weights", engine="other", name="MAIN NET")

    assert taken.status_code == HTTPStatus.CONFLICT, taken.text
    assert taken.json()["type"] == "network-name-taken"
    assert elsewhere.status_code == HTTPStatus.CREATED, elsewhere.text
    assert stored(instance) == sorted(
        hashlib.sha256(content).hexdigest() for content in (WEIGHTS, b"other weights")
    )


async def test_the_same_file_returns_the_engines_existing_network_whatever_it_is_called(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    first = (await upload(instance.client, WEIGHTS, name="Main net")).json()

    again = await upload(instance.client, WEIGHTS, name="Another", filename="again.bin")

    assert again.status_code == HTTPStatus.OK, again.text
    assert again.json() == first
    log = (await instance.client.get("/api/v1/audit")).json()["items"]
    assert [entry["action"] for entry in log].count("network.created") == 1
    assert "network.restored" not in [entry["action"] for entry in log]


async def test_the_same_file_may_be_a_network_of_two_engines_sharing_one_file(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    await instance.register_engine(stub_engine.url, name="Other")

    first = await upload(instance.client, WEIGHTS)
    second = await upload(instance.client, WEIGHTS, engine="other")

    assert (first.status_code, second.status_code) == (HTTPStatus.CREATED, HTTPStatus.CREATED)
    assert first.json()["sha256"] == second.json()["sha256"]
    assert stored(instance) == [hashlib.sha256(WEIGHTS).hexdigest()]


async def test_adding_a_network_is_audited(instance: Instance, stub_engine: StubEngineRepo) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)

    await upload(instance.client, WEIGHTS, name="Main net", filename="nn.bin")

    entry = (await instance.client.get("/api/v1/audit")).json()["items"][0]
    assert (entry["action"], entry["actor"]) == ("network.created", "ada")
    assert (entry["subject_type"], entry["subject_label"]) == ("network", "Main net")
    assert entry["details"] == {
        "engine": "stub",
        "sha256": hashlib.sha256(WEIGHTS).hexdigest(),
        "size": len(WEIGHTS),
        "source": "nn.bin",
    }


async def test_re_uploading_a_network_whose_file_went_missing_restores_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    first = (await upload(instance.client, WEIGHTS)).json()
    instance.networks_dir.joinpath(first["sha256"]).unlink()

    again = await upload(instance.client, WEIGHTS, name="Renamed", filename="again.bin")

    assert again.status_code == HTTPStatus.OK, again.text
    assert again.json() == first
    assert instance.networks_dir.joinpath(first["sha256"]).read_bytes() == WEIGHTS
    entry = (await instance.client.get("/api/v1/audit")).json()["items"][0]
    assert (entry["action"], entry["subject_label"]) == ("network.restored", "Main net")
    assert entry["details"] == {
        "engine": "stub",
        "state": {"from": "missing", "to": "live"},
        "source": "again.bin",
    }


async def test_re_uploading_a_deleted_network_restores_the_same_network(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    """Deleting a Network comes in a later ticket, so the row is deleted as it will be:
    its file removed and who and when recorded."""
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    first = (await upload(instance.client, WEIGHTS)).json()
    await connection.execute(
        text("UPDATE networks SET deleted_at = now(), deleted_by_id = added_by_id")
    )
    instance.networks_dir.joinpath(first["sha256"]).unlink()

    again = await upload(instance.client, WEIGHTS)

    assert again.status_code == HTTPStatus.OK, again.text
    assert again.json() == first
    assert instance.networks_dir.joinpath(first["sha256"]).read_bytes() == WEIGHTS
    entry = (await instance.client.get("/api/v1/audit")).json()["items"][0]
    assert entry["action"] == "network.restored"
    assert entry["details"]["state"] == {"from": "deleted", "to": "live"}


async def test_the_same_network_uploaded_at_once_makes_one_network(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        await instance.register_engine(stub_engine.url)
        responses: list[httpx2.Response] = []

        async def add(number: int) -> None:
            responses.append(await upload(instance.client, WEIGHTS, name=f"Net {number}"))

        async with anyio.create_task_group() as tasks:
            for number in range(6):
                tasks.start_soon(add, number)

        statuses = sorted(response.status_code for response in responses)
        assert statuses == [HTTPStatus.OK] * 5 + [HTTPStatus.CREATED], [r.text for r in responses]
        assert len({response.text for response in responses}) == 1
        assert stored(instance) == [hashlib.sha256(WEIGHTS).hexdigest()]


@pytest.mark.parametrize("other_engine", [None, "live", "missing"])
async def test_a_network_whose_commit_postgres_refuses_publishes_no_file(
    start_instance: StartInstance,
    own_database: str,
    stub_engine: StubEngineRepo,
    other_engine: str | None,
) -> None:
    """`other_engine` is how another Engine's Network of the same file is, if it has one.
    A file it already had stays where it was; one it lost stays lost, rather than coming
    back without a record of who brought it back."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        await instance.register_engine(stub_engine.url)
        if other_engine is not None:
            await instance.register_engine(stub_engine.url, name="Other")
            await upload(instance.client, WEIGHTS, engine="other")
        if other_engine == "missing":
            instance.networks_dir.joinpath(hashlib.sha256(WEIGHTS).hexdigest()).unlink()
        before = stored(instance)
        await refuse_commits_of_networks(own_database, refuse=True)
        # A browser that sees the 500 the instance answers, as a real one would.
        browser = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=instance.app, raise_app_exceptions=False),
            base_url=instance.url,
            headers=CSRF,
            cookies=instance.client.cookies,
        )
        async with browser:
            refused = await upload(browser, WEIGHTS)

        assert refused.status_code == HTTPStatus.INTERNAL_SERVER_ERROR, refused.text
        assert stored(instance) == before
        await refuse_commits_of_networks(own_database, refuse=False)
        retried = await upload(instance.client, WEIGHTS)
        assert retried.status_code == HTTPStatus.CREATED, retried.text
        assert stored(instance) == [hashlib.sha256(WEIGHTS).hexdigest()]


async def refuse_commits_of_networks(url: str, *, refuse: bool) -> None:
    """Make Postgres refuse, at COMMIT, any transaction that adds a Network, through a
    deferred constraint trigger, or stop refusing."""
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        if refuse:
            await connection.execute(
                text(
                    "CREATE FUNCTION refuse_network() RETURNS trigger LANGUAGE plpgsql AS"
                    " $$ BEGIN RAISE EXCEPTION 'refused at commit'; END $$"
                )
            )
            await connection.execute(
                text(
                    "CREATE CONSTRAINT TRIGGER refuse_network AFTER INSERT ON networks"
                    " DEFERRABLE INITIALLY DEFERRED FOR EACH ROW"
                    " EXECUTE FUNCTION refuse_network()"
                )
            )
        else:
            await connection.execute(text("DROP TRIGGER refuse_network ON networks"))
            await connection.execute(text("DROP FUNCTION refuse_network()"))
    await engine.dispose()
