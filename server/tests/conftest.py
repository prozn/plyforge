"""The scenario-test harness.

The real instance runs over the httpx2 ASGI transport against a real Postgres from
testcontainers. Alembic migrates the database once per session, and each test
runs inside a transaction that is rolled back afterwards. Time is controlled
through a fake clock.
"""

import itertools
import logging
import re
import secrets
import uuid
from collections import deque
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cache
from http import HTTPStatus
from typing import TYPE_CHECKING, NoReturn

import anyio
import httpx2
import pg_in_container
import pytest
from argon2 import PasswordHasher
from asgi_lifespan import LifespanManager
from fake_fastchess import SIX_PAIRS_DEV_AHEAD, Staging, fake_fastchess
from fake_github import FakeGitHub
from fake_toolchain import BASICS, DUMP, GCC_DUMP, FakeTools, c_compiler
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool
from stub_engine import DEFAULT_BENCH, StubEngineRepo
from webhook_receiver import WebhookReceiver

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi import FastAPI

    from plyforge_protocol import Sign

from sse_client import EventStream, event_stream

from plyforge.api import webhook_events
from plyforge.app import bind_instance, build_app, instance_services
from plyforge.db import Database, run_migrations
from plyforge.draws import SystemDraws
from plyforge.security import Passwords
from plyforge.services import Services
from plyforge.settings import Settings
from plyforge.webhooks import TIMEOUT_SECONDS as WEBHOOK_TIMEOUT_SECONDS
from plyforge.workers import SERVER_VERSION
from plyforge_protocol import PROTOCOL_VERSION, PROTOCOL_VERSION_HEADER, WORKER_ID_HEADER
from plyforge_worker.builds import binary_cache_dir
from plyforge_worker.capabilities import ProbeOptions, probe_machine
from plyforge_worker.config import WorkerConfig
from plyforge_worker.worker import Relaunch, Worker
from scratch_postgres import ScratchPostgres, scratch_postgres

CSRF = {"X-Plyforge-CSRF": "1"}
# The bench of the stub engine's `patch` branch, which `register_stub_engine` commits.
PATCH_BENCH = 7654321
# The password `Instance.join` gives everyone who joins.
PASSWORD = "correct horse battery"  # noqa: S105  # test accounts only
# How long a real worker's pending PGN uploads may take once its test is done: many
# times what an upload to the in-process instance takes.
UPLOADS_SECONDS = 10
SETUP_LINK = re.compile(r"(?P<link>\S+/setup\?token=\S+)")


# What a typical Linux worker's toolchain probe finds.
TOOLS = {"git": "2.53.0", "make": "4.4.1", "gcc": "15.2.0"}
CPU_FLAGS = ["sse2", "sse41", "sse42", "popcnt", "avx", "avx2", "bmi2"]


def hello(
    threads: int = 4, name: str = "box-1", cpu: str | None = None, **capabilities: object
) -> dict[str, object]:
    """A worker's `hello` body: a Linux machine with gcc, unless `capabilities` say
    otherwise. Every compiler in its tools sees CPU_FLAGS, unless `cpu_flags` says."""
    body = {
        "os": "linux",
        "arch": "x86_64",
        "threads": threads,
        "cpu": cpu,
        "tools": TOOLS,
        **capabilities,
    }
    tools = body["tools"]
    assert isinstance(tools, dict)
    body.setdefault(
        "cpu_flags", {name: CPU_FLAGS for name in tools if name in {"gcc", "clang", "rust"}}
    )
    return {"name": name, "version": SERVER_VERSION, "capabilities": body}


HELLO = hello()


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def postgres() -> Iterator[ScratchPostgres]:
    with scratch_postgres() as server:
        yield server


@pytest.fixture(scope="session")
def database_url(postgres: ScratchPostgres) -> str:
    return postgres.url


@pytest.fixture(scope="session")
def pg_tools(postgres: ScratchPostgres, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A `pg_bin_dir` whose `pg_dump` and `pg_restore` run the real tools inside the
    tests' Postgres container (`tools/pg_in_container.py`)."""
    directory = tmp_path_factory.mktemp("pg-tools")
    pg_in_container.install(postgres.container, directory)
    return directory


# A draft's per-side settings, in the flat names `draft` takes: `dev_threads` and so on.
SIDE_SETTINGS = ("profile", "threads", "hash", "network")


def draft(settings: Mapping[str, object]) -> dict[str, object]:
    """A test draft from flat settings: `engine` (both sides' unless `base_engine`),
    `dev_ref`, `base_ref`, `dev_bench` and `base_bench`, `type`, `preset` and `title`, and the
    rest as Overrides: `dev_threads` overrides Dev's threads, and `sprt`, a dict of the
    hypotheses with `model` for the Elo model, its SPRT settings."""
    rest = dict(settings)
    engine = rest.pop("engine", "stub")
    base_engine = rest.pop("base_engine", engine)
    body: dict[str, object] = {
        "dev": {"engine": engine, "ref": rest.pop("dev_ref"), "bench": rest.pop("dev_bench", None)},
        "base": {
            "engine": base_engine,
            "ref": rest.pop("base_ref"),
            "bench": rest.pop("base_bench", None),
        },
    }
    for key in ("type", "preset", "title"):
        if key in rest:
            body[key] = rest.pop(key)
    sprt = rest.pop("sprt", None)
    if isinstance(sprt, Mapping):
        rest.update({"elo_model" if k == "model" else k: v for k, v in sprt.items()})
    overrides: dict[str, object] = {"dev": {}, "base": {}}
    for key, value in rest.items():
        side, _, name = key.partition("_")
        target = overrides.get(side) if name in SIDE_SETTINGS else overrides
        assert isinstance(target, dict)
        target[name if name in SIDE_SETTINGS else key] = value
    body["overrides"] = overrides
    return body


def spsa_draft(**settings: object) -> dict[str, object]:
    """An SPSA draft tuning one configuration, which plays both sides: `engine`, `ref`
    and `bench` (the stub engine's `patch`, unless they say otherwise), `preset` and
    `title` as given, and the rest as Overrides, the per-side ones such as `threads`
    without a side."""
    tuned = {
        "engine": settings.pop("engine", "stub"),
        "ref": settings.pop("ref", "patch"),
        "bench": settings.pop("bench", None),
    }
    body: dict[str, object] = {"type": "spsa", "tuned": tuned}
    for key in ("preset", "title"):
        if key in settings:
            body[key] = settings.pop(key)
    body["overrides"] = settings
    return body


async def edit_instance_defaults(
    client: httpx2.AsyncClient, test_type: str, **changes: object
) -> httpx2.Response:
    """Save the instance's defaults for `test_type` as they are, with `changes`."""
    path = f"/api/v1/instance/defaults/{test_type}"
    current = (await client.get(path)).json()
    return await client.put(path, json={**current, **changes})


class FakeClock:
    def __init__(self) -> None:
        self._now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        self._now += delta


class FakeDraws:
    """An SPSA test's random draws, as a test chooses them. Queued signs are drawn
    first, in order; the rest of the draws are random, as on a real instance."""

    def __init__(self) -> None:
        self._signs: deque[Sign] = deque()
        self._random = SystemDraws()

    def queue_signs(self, *signs: Sign) -> None:
        """Draw `signs` next: one per parameter, in parameter order, for each
        Perturbation drawn in turn."""
        self._signs.extend(signs)

    def sign(self) -> Sign:
        return self._signs.popleft() if self._signs else self._random.sign()

    def fraction(self) -> float:
        return self._random.fraction()


@dataclass
class Instance:
    """A running instance as a browser would see it."""

    client: httpx2.AsyncClient
    clock: FakeClock
    draws: FakeDraws
    caplog: pytest.LogCaptureFixture
    # The app's transport, for clients other than the browser, such as workers.
    transport: httpx2.ASGITransport
    url: str
    app: FastAPI
    # Closes the extra browsers when the instance stops.
    stack: AsyncExitStack
    # The GitHub the instance signs people in with, once an admin turns it on.
    github: FakeGitHub
    # The instance's `/data`.
    data_dir: Path
    # Where its webhooks are delivered, whatever their URL.
    webhooks: WebhookReceiver

    async def deliver_webhooks(self) -> None:
        """Run one pass of the background task that delivers webhooks, as it runs every
        few seconds on a real instance. It has delivered what was due once this returns."""
        services = self.app.state.services
        assert isinstance(services, Services)
        await webhook_events.deliver(services)

    @property
    def books_dir(self) -> Path:
        """Where the instance keeps each Book's plain text, named by its SHA-256."""
        return self.data_dir / "books"

    @property
    def networks_dir(self) -> Path:
        """Where the instance keeps each Network's file, named by its SHA-256."""
        return self.data_dir / "networks"

    def events(
        self,
        path: str,
        headers: dict[str, str] | None = None,
        browser: httpx2.AsyncClient | None = None,
    ) -> AbstractAsyncContextManager[EventStream]:
        """Open an event stream as a browser would, with its session cookie: the main
        browser's, unless `browser` says otherwise."""
        cookies = (browser or self.client).cookies
        cookie = "; ".join(f"{name}={value}" for name, value in cookies.items())
        return event_stream(self.app, f"{self.url}{path}", {"Cookie": cookie, **(headers or {})})

    async def browser(self) -> httpx2.AsyncClient:
        """Another browser, with cookies of its own, signed out."""
        return await self.stack.enter_async_context(
            httpx2.AsyncClient(transport=self.transport, base_url=self.url, headers=CSRF)
        )

    async def invite(self, role: str = "member", **body: object) -> str:
        """An Invite the signed-in admin creates; returns its token."""
        response = await self.client.post("/api/v1/invites", json={"role": role, **body})
        assert response.status_code == HTTPStatus.CREATED, response.text
        return httpx2.URL(response.json()["link"]).params["invite"]

    async def join(self, username: str, role: str = "member", **body: object) -> httpx2.AsyncClient:
        """A new browser signed in as `username`, who joined by an Invite with `role`
        from the signed-in admin."""
        token = await self.invite(role, **body)
        browser = await self.browser()
        response = await browser.post(
            "/auth/register",
            json={"username": username, "password": PASSWORD, "invite": token},
        )
        assert response.status_code == HTTPStatus.CREATED, response.text
        return browser

    async def enable_github(self) -> None:
        """Turn on GitHub sign-in with the fake GitHub's OAuth app, as the signed-in
        admin."""
        response = await self.client.patch(
            "/api/v1/instance/settings",
            json={
                "github_sign_in": True,
                "github_client_id": self.github.client_id,
                "github_client_secret": self.github.client_secret,
            },
        )
        assert response.status_code == HTTPStatus.OK, response.text

    async def github_sign_in(self, browser: httpx2.AsyncClient, login: str, **params: str) -> str:
        """Go through GitHub's sign-in as `login` in `browser`, starting with `params`;
        returns the page the instance sends the browser to afterwards."""
        start = await browser.get("/auth/github/start", params=params)
        assert start.status_code == HTTPStatus.SEE_OTHER, start.text
        callback = await browser.get(self.github.authorize(start.headers["location"], login))
        assert callback.status_code == HTTPStatus.SEE_OTHER, callback.text
        return callback.headers["location"]

    async def github_link(self, browser: httpx2.AsyncClient, login: str) -> str:
        """Link GitHub as `login` to the account signed in in `browser`, as its Account
        page does; returns the page the instance sends the browser to afterwards."""
        start = await browser.post("/auth/github/link")
        assert start.status_code == HTTPStatus.OK, start.text
        callback = await browser.get(self.github.authorize(start.json()["url"], login))
        assert callback.status_code == HTTPStatus.SEE_OTHER, callback.text
        return callback.headers["location"]

    async def open_registration(self) -> None:
        """Let people register without an Invite, as the signed-in admin."""
        response = await self.client.patch(
            "/api/v1/instance/settings", json={"open_registration": True}
        )
        assert response.status_code == HTTPStatus.OK, response.text
        assert response.json()["open_registration"] is True

    def setup_link(self) -> str:
        """The most recent setup link the instance printed to its log."""
        records = [*self.caplog.get_records("setup"), *self.caplog.records]
        links = [m["link"] for r in records if (m := SETUP_LINK.search(r.getMessage()))]
        assert links, "the instance printed no setup link"
        return links[-1]

    def setup_token(self) -> str:
        return httpx2.URL(self.setup_link()).params["token"]

    async def create_first_admin(self, username: str = "ada") -> str:
        """Create the first admin through the setup link; returns their password."""
        password = secrets.token_urlsafe()
        response = await self.client.post(
            "/auth/setup",
            json={"token": self.setup_token(), "username": username, "password": password},
        )
        assert response.status_code == HTTPStatus.CREATED, response.text
        return password

    async def register_engine(
        self, repo_url: str, name: str = "Stub", build_dir: str = "src"
    ) -> dict:
        response = await self.client.post(
            "/api/v1/engines", json={"name": name, "repo_url": repo_url, "build_dir": build_dir}
        )
        assert response.status_code == HTTPStatus.CREATED, response.text
        return response.json()

    async def create_test(
        self,
        engine: str,
        dev_ref: str,
        base_ref: str,
        games: int = 12,
        tc: str = "10+0.1",
        **settings: object,
    ) -> dict:
        """Create a Fixed-games test, at 10+0.1 unless `tc` says otherwise, with any
        other `settings` as `draft` takes them."""
        response = await self.client.post(
            "/api/v1/tests",
            json=draft(
                {
                    "engine": engine,
                    "dev_ref": dev_ref,
                    "base_ref": base_ref,
                    "tc": tc,
                    "games": games,
                    **settings,
                }
            ),
        )
        assert response.status_code == HTTPStatus.CREATED, response.text
        return response.json()

    async def register_stub_engine(self, stub_engine: StubEngineRepo) -> None:
        """Sign in the first admin and register the stub engine with a `patch` branch."""
        await self.create_first_admin()
        stub_engine.commit(bench=PATCH_BENCH, message="Faster search", branch="patch")
        await self.register_engine(stub_engine.url)

    async def create_stub_test(
        self, stub_engine: StubEngineRepo, games: int, tc: str = "10+0.1", **settings: object
    ) -> int:
        """Register the stub engine with a `patch` branch, and create a Fixed-games
        test of `patch` against `main`, with any other `settings` as `draft` takes them;
        returns the test's ID."""
        await self.register_stub_engine(stub_engine)
        test = await self.create_test(
            "stub", dev_ref="patch", base_ref="main", games=games, tc=tc, **settings
        )
        return test["id"]

    async def new_worker_token(self, label: str = "home lab") -> dict:
        response = await self.client.post("/api/v1/worker-tokens", json={"label": label})
        assert response.status_code == HTTPStatus.CREATED, response.text
        return response.json()


def worker_client(
    instance: Instance,
    token: str,
    worker_id: uuid.UUID | None = None,
    protocol_version: int = PROTOCOL_VERSION,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> httpx2.AsyncClient:
    """A bare worker-protocol client, for driving the protocol call by call, over
    `transport` if given."""
    return httpx2.AsyncClient(
        transport=transport or instance.transport,
        base_url=instance.url,
        headers={
            "Authorization": f"Bearer {token}",
            WORKER_ID_HEADER: str(worker_id or uuid.uuid4()),
            PROTOCOL_VERSION_HEADER: str(protocol_version),
        },
    )


NewDatabase = Callable[[], Awaitable[str]]


@pytest.fixture
async def new_database(database_url: str) -> AsyncGenerator[NewDatabase]:
    """Makes databases of the test's own with no schema, whose commits are real. Each
    is dropped afterwards."""
    names: list[str] = []
    server = create_async_engine(database_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)

    async def new() -> str:
        name = f"scratch_{uuid.uuid4().hex}"
        async with server.connect() as connection:
            await connection.execute(text(f'CREATE DATABASE "{name}"'))
        names.append(name)
        return make_url(database_url).set(database=name).render_as_string(hide_password=False)

    try:
        yield new
    finally:
        async with server.connect() as connection:
            for name in names:
                await connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        await server.dispose()


@pytest.fixture
async def empty_database(new_database: NewDatabase) -> str:
    """A database of the test's own with no schema, whose commits are real. Dropped
    afterwards."""
    return await new_database()


@pytest.fixture
async def own_database(empty_database: str) -> str:
    """A database of the test's own, migrated, whose commits are real: requests on it
    run at once, each on a connection of its own. Dropped afterwards."""
    await anyio.to_thread.run_sync(run_migrations, empty_database)
    return empty_database


@pytest.fixture
def one_connection(own_database: str) -> Database:
    """A database whose pool holds a single connection, so a request that keeps it while
    it waits on something slow makes every other request fail."""
    return Database(create_async_engine(own_database, pool_size=1, max_overflow=0, pool_timeout=1))


@asynccontextmanager
async def _holding(url: str, lock: str) -> AsyncGenerator[None]:
    """A transaction elsewhere that holds the lock `lock` takes for the block, which
    pauses a request that needs that row or table at that point."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection, connection.begin():
            await connection.execute(text(lock))
            yield
    finally:
        await engine.dispose()


async def until_waiting(url: str, done: Callable[[], bool], waiting: int) -> list[str]:
    """Until `done` holds or `waiting` connections wait on a lock, for up to 10 seconds.
    The queries that wait, each on one line, or none once `done` holds."""
    engine = create_async_engine(url, poolclass=NullPool)
    query = text(
        "SELECT query FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    try:
        with anyio.fail_after(10):
            while not done():
                async with engine.connect() as connection:
                    queries = (await connection.scalars(query)).all()
                if len(queries) >= waiting:
                    return [" ".join(q.split()) for q in queries]
                await anyio.sleep(0.02)
        return []
    finally:
        await engine.dispose()


async def race(
    url: str,
    lock: str,
    paused: Callable[[], Awaitable[httpx2.Response]],
    meanwhile: Callable[[], Awaitable[httpx2.Response]],
    *,
    at: str,
) -> tuple[httpx2.Response, httpx2.Response]:
    """Start `paused`, a request that `lock`, held elsewhere, pauses partway; then start
    `meanwhile`, and let both finish once it has finished or waits too.

    `at` is part of the query `paused` must pause at. Without the check, a lock that
    pauses it too early, too late or never leaves a test that passes on broken code."""
    responses: dict[str, httpx2.Response] = {}

    async def run(name: str, request: Callable[[], Awaitable[httpx2.Response]]) -> None:
        responses[name] = await request()

    async with anyio.create_task_group() as tasks, _holding(url, lock):
        tasks.start_soon(run, "paused", paused)
        pauses = await until_waiting(url, lambda: "paused" in responses, waiting=1)
        tasks.start_soon(run, "meanwhile", meanwhile)
        await until_waiting(url, lambda: "meanwhile" in responses, waiting=2)
    assert pauses, f"the request never paused; expected it to at {at!r}"
    assert any(at in query for query in pauses), f"paused at {pauses}, not at {at!r}"
    return responses["paused"], responses["meanwhile"]


async def refuse_commits(url: str, table: str, *, refuse: bool) -> None:
    """Make Postgres refuse, at COMMIT, any transaction that adds a row to `table`, through
    a deferred constraint trigger, or stop refusing."""
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        if refuse:
            await connection.execute(
                text(
                    "CREATE FUNCTION refuse_row() RETURNS trigger LANGUAGE plpgsql AS"
                    " $$ BEGIN RAISE EXCEPTION 'refused at commit'; END $$"
                )
            )
            await connection.execute(
                text(
                    f"CREATE CONSTRAINT TRIGGER refuse_row AFTER INSERT ON {table}"
                    " DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION refuse_row()"
                )
            )
        else:
            await connection.execute(text(f"DROP TRIGGER refuse_row ON {table}"))
            await connection.execute(text("DROP FUNCTION refuse_row()"))
    await engine.dispose()


@pytest.fixture
async def connection(database_url: str) -> AsyncGenerator[AsyncConnection]:
    """One connection per test, inside a transaction that is always rolled back."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()
    await engine.dispose()


@dataclass
class RawWorker:
    client: httpx2.AsyncClient
    hello: dict[str, object]
    # The CPUs each Batch it was leased takes, by ID.
    leased: dict[int, list[int]] = field(default_factory=dict)

    async def restart(self) -> None:
        """Say hello again, as the worker does when it starts."""
        response = await self.client.post("/worker/hello", json=self.hello)
        assert response.status_code == HTTPStatus.OK, response.text

    def all_cpus(self) -> dict[str, object]:
        """Every CPU it plays on, as a request says they are free."""
        capabilities = self.hello["capabilities"]
        assert isinstance(capabilities, dict)
        return {"threads": capabilities["threads"], "cpu_list": capabilities.get("cpu_list")}

    def _playing_beside(self, free: dict[str, object]) -> list[int]:
        """The Batches it was leased on none of the CPUs `free`."""
        named = free.get("cpu_list")
        if not isinstance(named, list):
            assert free == self.all_cpus(), "say what plays: the free CPUs are only counted"
            return []
        return [batch for batch, lane in self.leased.items() if set(lane).isdisjoint(named)]

    async def ask(
        self, free: dict[str, object] | None = None, playing: list[int] | None = None
    ) -> httpx2.Response:
        """Ask for a Batch on the `free` CPUs, by default all of them, while it plays the
        Batches `playing`, by default those it was leased on the other CPUs."""
        free = free or self.all_cpus()
        if playing is None:
            playing = self._playing_beside(free)
        response = await self.client.post("/worker/batch", json={"free": free, "playing": playing})
        if response.is_success and (batch := response.json()["batch"]) is not None:
            self.leased[batch["id"]] = batch["lane"]["cpu_list"] or []
        return response

    async def request_batch(
        self,
        *,
        bench: bool = True,
        free: dict[str, object] | None = None,
        playing: list[int] | None = None,
    ) -> dict | None:
        """`ask` for a Batch on the `free` CPUs while it plays `playing` and, unless `bench`
        is False, bench it as a worker does before playing: at the stub engine's bench of
        each side's Revision, `patch` or `main`, and 1M nps."""
        response = await self.ask(free, playing)
        assert response.status_code == HTTPStatus.OK, response.text
        batch = response.json()["batch"]
        if batch is not None and bench:
            slots = batch["concurrency"]
            benches = {"patch": PATCH_BENCH, "main": DEFAULT_BENCH}
            reply = await self.client.post(
                f"/worker/batch/{batch['id']}/bench",
                json={
                    side: {"nodes": [benches[batch[side]["ref"]]] * slots, "nps": [1e6] * slots}
                    for side in ("dev", "base")
                },
            )
            assert reply.status_code == HTTPStatus.OK, reply.text
            assert reply.json()["action"] == "play", reply.text
        return batch

    async def report(self, batch_id: int, **report: object) -> httpx2.Response:
        return await self.client.post(f"/worker/batch/{batch_id}/report", json=report)


async def setup_test(
    instance: Instance, stub_engine: StubEngineRepo, games: int, tc: str = "10+0.1"
) -> tuple[int, str]:
    """Create a Fixed-games test and a worker token; returns the test ID and the token."""
    test_id = await instance.create_stub_test(stub_engine, games, tc)
    token = (await instance.new_worker_token())["token"]
    return test_id, token


@asynccontextmanager
async def raw_worker(
    instance: Instance,
    token: str,
    threads: int,
    worker_id: uuid.UUID | None = None,
    *,
    hello_body: dict[str, object] | None = None,
) -> AsyncGenerator[RawWorker]:
    """A worker that said hello with `hello_body`, by default `hello(threads)`."""
    body = hello_body or hello(threads)
    async with worker_client(instance, token, worker_id) as client:
        response = await client.post("/worker/hello", json=body)
        assert response.status_code == HTTPStatus.OK, response.text
        yield RawWorker(client, body)


def drawn_pairs(pairs: str, count: int) -> dict[str, object]:
    """A report of `count` finished pairs, numbered `pairs`, each with two draws."""
    return {
        "finished": pairs,
        "pentanomial": [0, 0, count, 0, 0],
        "wins": 0,
        "losses": 0,
        "draws": 2 * count,
        "endings": {"normal": 2 * count},
    }


StartInstance = Callable[..., AbstractAsyncContextManager[Instance]]

# Argon2 at its lowest cost: the real hashing, at a fraction of a millisecond.
CHEAP_PASSWORDS = Passwords(PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))


@cache
def shared_app() -> FastAPI:
    """The app every test's Instance runs on. Building its routes costs ~75 ms, so it
    is built once and each Instance binds its own Services to it."""
    return build_app()


@pytest.fixture
def start_instance(
    connection: AsyncConnection,
    database_url: str,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    github: FakeGitHub,
) -> StartInstance:
    """Start an instance. Starting it again in the same test models a restart."""
    caplog.set_level(logging.INFO, logger="plyforge")
    clock = FakeClock()
    draws = FakeDraws()
    receiver = WebhookReceiver()
    running = False

    @asynccontextmanager
    async def start(
        url: str = "http://plyforge.test",
        database: Database | None = None,
        webhook_timeout_seconds: float = WEBHOOK_TIMEOUT_SECONDS,
        *,
        migrate: bool = False,
        **overrides: object,
    ) -> AsyncGenerator[Instance]:
        """`database` replaces the test's rolled-back connection, for a test that needs
        requests to run truly at once. `webhook_timeout_seconds` shortens each webhook
        attempt, for a test of one that times out. `migrate` upgrades the schema at
        startup, as a real instance does: give it a database of the test's own, with
        `database_url` overridden to match."""
        settings = Settings.model_validate(
            {
                "url": url,
                "database_url": database_url,
                "data_dir": tmp_path / "data",
                "allow_file_repos": True,
                **overrides,
            }
        )
        services = instance_services(
            settings,
            database=database or Database(connection),
            clock=clock,
            draws=draws,
            passwords=CHEAP_PASSWORDS,
            github_transport=github.transport,
            webhook_transport=receiver.transport,
            # Tests deliver with `Instance.deliver_webhooks`, so nothing races them.
            webhook_poll_seconds=None,
            webhook_timeout_seconds=webhook_timeout_seconds,
        )
        nonlocal running
        assert not running, "Instances share the session's app, so run one at a time"
        app = (
            build_app(settings.web_dir, trusted_proxies=settings.trusted_proxies)
            if settings.web_dir is not None or settings.trusted_proxies
            else shared_app()
        )
        bind_instance(app, services, migrate=migrate)
        transport = httpx2.ASGITransport(app=app)
        running = True
        try:
            async with (
                LifespanManager(app),
                httpx2.AsyncClient(transport=transport, base_url=url, headers=CSRF) as client,
                AsyncExitStack() as stack,
            ):
                yield Instance(
                    client=client,
                    clock=clock,
                    draws=draws,
                    caplog=caplog,
                    transport=transport,
                    url=url,
                    app=app,
                    stack=stack,
                    github=github,
                    data_dir=settings.data_dir,
                    webhooks=receiver,
                )
        finally:
            running = False

    return start


@pytest.fixture
def github() -> FakeGitHub:
    """GitHub, with an OAuth app registered for the instance at http://plyforge.test."""
    return FakeGitHub()


@pytest.fixture
async def instance(start_instance: StartInstance) -> AsyncGenerator[Instance]:
    async with start_instance() as running:
        yield running


@pytest.fixture(scope="session")
def stub_engine_template(tmp_path_factory: pytest.TempPathFactory) -> StubEngineRepo:
    """The stub engine's repo as it starts, which every test's copy starts from."""
    return StubEngineRepo.create(tmp_path_factory.mktemp("template") / "stub-engine.git")


@pytest.fixture
def stub_engine(tmp_path: Path, stub_engine_template: StubEngineRepo) -> StubEngineRepo:
    """An engine's git repo, served over `file://` as its git host."""
    return stub_engine_template.copy(tmp_path / "hosts" / "stub-engine.git")


@pytest.fixture(scope="session")
def shared_builds(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Engine builds every test's real worker shares. The stub engine's commits have the
    same SHAs in every test, so each Revision is compiled once per run."""
    return tmp_path_factory.mktemp("builds")


StartWorker = Callable[..., AbstractAsyncContextManager[Worker]]


def host_cc_as_gcc() -> FakeTools:
    """Tools whose probe finds git, make and the host's `cc` and `c++`, which build the
    stub engine, answering as the recorded GCC 15.2. Start a worker with `--cc cc --cxx
    c++` to probe them."""
    return FakeTools({**BASICS, **c_compiler("cc", "c++", GCC_DUMP)})


def idle_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The worker's log lines on how much of each fastchess run's slot time was idle."""
    return [r.getMessage() for r in caplog.records if r.getMessage().endswith("idle")]


def _no_relaunch(version: str) -> NoReturn:
    pytest.fail(f"the worker relaunched as {version}")


@pytest.fixture
def start_worker(instance: Instance, tmp_path: Path, shared_builds: Path) -> StartWorker:
    """Start a real worker loop against the instance, with the fake fastchess replaying
    `stream`. Its home keeps engine builds in `shared_builds`. Its clock for timing
    fastchess runs ticks one second at each read, from 0."""
    home = tmp_path / "worker"
    builds = binary_cache_dir(home)
    builds.parent.mkdir(parents=True)
    builds.symlink_to(shared_builds, target_is_directory=True)

    @asynccontextmanager
    async def start(  # noqa: PLR0913  # one keyword option per faked boundary
        token: str,
        threads: int,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        staging: Staging | None = None,
        stream: Path = SIX_PAIRS_DEV_AHEAD,
        worker_id: uuid.UUID | None = None,
        tools: FakeTools | None = None,
        auto_update: bool = True,
        relaunch: Relaunch = _no_relaunch,
        relative_home: bool = False,
        uploading: bool = True,
        cpus: Sequence[int] | None = None,
    ) -> AsyncGenerator[Worker]:
        """The worker probes `tools`, which answer the probe's commands from recorded
        output, as it would the real ones. By default they are `host_cc_as_gcc`, whose
        compilers it is pinned to with `--cc` and `--cxx`. It relaunches as another version
        with `relaunch`, which by default fails the test. With `relative_home`, it is
        given its home relative to the current directory, as `--home` can be. Without
        `uploading`, a Lane uploads PGNs itself rather than in the background. With
        `cpus`, one per thread, it pins its games and benches to them."""
        config = WorkerConfig(
            url=instance.url,
            token=token,
            worker_id=worker_id or uuid.uuid4(),
            name="box-1",
            auto_update=auto_update,
        )
        pinned = None if cpus is None else tuple(cpus)
        tools = tools or host_cc_as_gcc()
        host_cc = ("cc", *DUMP) in tools.outputs
        options = ProbeOptions(
            threads=threads,
            cpus=pinned,
            cc="cc" if host_cc else None,
            cxx="c++" if host_cc else None,
        )
        async with httpx2.AsyncClient(
            transport=transport or instance.transport, base_url=instance.url
        ) as http:
            worker = Worker(
                config,
                http=http,
                home=home.relative_to(home.cwd(), walk_up=True) if relative_home else home,
                probe=lambda: probe_machine(options, tools),
                fastchess=fake_fastchess(tmp_path, stream, staging),
                relaunch=relaunch,
                run_clock=itertools.count().__next__,
            )
            await worker.hello()
            # Its PGN uploads run beside the test, and are in by the end of the block:
            # one the instance keeps refusing would retry for ever.
            with anyio.CancelScope() as uploads:
                async with worker.uploading() if uploading else nullcontext():
                    try:
                        yield worker
                    finally:
                        uploads.deadline = anyio.current_time() + UPLOADS_SECONDS
            if uploads.cancelled_caught:
                raise TimeoutError("the worker's PGN uploads never got in")

    return start
