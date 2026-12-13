"""`plyforge access`: what an admin runs, with the instance stopped, to check and take
back access after restoring a backup from an earlier point in time.

Each command runs as a real process against the instance's database. The instance is
started again afterwards, as the admin would, and checked through the API.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2
import pytest
from test_api_tokens import scripted
from test_backups import plyforge

from conftest import HELLO, PASSWORD, worker_client
from plyforge.db import Database, run_migrations

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager
    from pathlib import Path

    from conftest import Instance, NewDatabase, StartInstance

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio


class Stopped:
    """An instance on a database of the test's own, whose commits are real, so the
    command and the instance's next start see them."""

    def __init__(
        self, start_instance: StartInstance, url: str, data_dir: Path, pg_tools: Path
    ) -> None:
        self._start_instance = start_instance
        self.url = url
        self.data_dir = data_dir
        self.pg_tools = pg_tools

    def start(self) -> AbstractAsyncContextManager[Instance]:
        return self._start_instance(
            database=Database.connect(self.url), database_url=self.url, data_dir=self.data_dir
        )

    async def access(self, *args: str) -> str:
        """Run `plyforge access …`; returns what it printed."""
        result = await plyforge(
            "access",
            *args,
            database_url=self.url,
            data_dir=self.data_dir,
            pg_tools=self.pg_tools,
        )
        assert result.returncode == 0, result.stderr.decode()
        return result.stdout.decode()

    async def access_fails(self, *args: str) -> str:
        """Run `plyforge access …`, which must fail; returns its error."""
        result = await plyforge(
            "access",
            *args,
            database_url=self.url,
            data_dir=self.data_dir,
            pg_tools=self.pg_tools,
        )
        assert result.returncode != 0, result.stdout.decode()
        return result.stderr.decode()


@pytest.fixture
async def stopped(
    start_instance: StartInstance, new_database: NewDatabase, pg_tools: Path, tmp_path: Path
) -> Stopped:
    url = await new_database()
    await anyio.to_thread.run_sync(run_migrations, url)
    return Stopped(start_instance, url, tmp_path / "data", pg_tools)


async def test_sign_out_ends_every_session(stopped: Stopped) -> None:
    async with stopped.start() as old:
        password = await old.create_first_admin()
        bob = await old.join("bob")
        cookies = [dict(old.client.cookies), dict(bob.cookies)]

    printed = await stopped.access("sign-out")

    async with stopped.start() as new:
        for jar in cookies:
            new.client.cookies.clear()
            new.client.cookies.update(jar)
            me = await new.client.get("/api/v1/me")
            assert me.status_code == HTTPStatus.UNAUTHORIZED
        signed_in = await new.client.post(
            "/auth/sign-in", json={"username": "bob", "password": PASSWORD}
        )
        assert signed_in.status_code == HTTPStatus.OK
        await new.client.post("/auth/sign-in", json={"username": "ada", "password": password})
        log = (await new.client.get("/api/v1/audit")).json()["items"]

    assert printed == "Ended 2 sessions.\n"
    assert (log[0]["action"], log[0]["actor"], log[0]["details"]) == (
        "instance.sessions_ended",
        None,
        {"sessions": 2},
    )


async def test_revoke_tokens_revokes_every_api_and_worker_token(stopped: Stopped) -> None:
    async with stopped.start() as old:
        await old.create_first_admin()
        bob = await old.join("bob")
        worker_token = (await bob.post("/api/v1/worker-tokens", json={"label": "lab"})).json()
        api_token = (
            await old.client.post("/api/v1/api-tokens", json={"label": "ci", "scope": "read"})
        ).json()
        admin = dict(old.client.cookies)

    printed = await stopped.access("revoke-tokens")

    async with stopped.start() as new:
        async with worker_client(new, worker_token["token"]) as worker:
            hello = await worker.post("/worker/hello", json=HELLO)
        async with scripted(new, api_token["token"]) as script:
            me = await script.get("/api/v1/me")
        new.client.cookies.update(admin)
        listed = await new.client.get("/api/v1/api-tokens")
        log = (await new.client.get("/api/v1/audit")).json()["items"]

    assert printed == "Revoked 1 API token and 1 worker token.\n"
    assert (hello.status_code, hello.json()["type"]) == (HTTPStatus.UNAUTHORIZED, "token-revoked")
    assert me.status_code == HTTPStatus.UNAUTHORIZED
    assert listed.json()["items"] == []
    assert (log[0]["action"], log[0]["actor"], log[0]["details"]) == (
        "instance.tokens_revoked",
        None,
        {"api_tokens": 1, "worker_tokens": 1},
    )


async def test_revoke_links_stops_every_unused_invite_and_reset_link(stopped: Stopped) -> None:
    async with stopped.start() as old:
        await old.create_first_admin()
        await old.join("bob")
        invite = await old.invite()
        made = await old.client.post("/api/v1/users/bob/password-reset")
        reset = httpx2.URL(made.json()["link"]).params["token"]

    printed = await stopped.access("revoke-links")

    async with stopped.start() as new:
        joined = await new.client.post(
            "/auth/register", json={"username": "eve", "password": PASSWORD, "invite": invite}
        )
        reset_used = await new.client.post(
            "/auth/password-reset", json={"token": reset, "password": "the admin's choice"}
        )

    assert printed == "Revoked 1 Invite and 1 password-reset link.\n"
    assert joined.json()["type"] == "invite-invalid"
    assert reset_used.json()["type"] == "reset-link-invalid"


async def test_deactivate_takes_away_each_accounts_access(stopped: Stopped) -> None:
    async with stopped.start() as old:
        await old.create_first_admin()
        bob = await old.join("bob")
        await old.join("carol", role="admin")
        worker_token = (await bob.post("/api/v1/worker-tokens", json={"label": "lab"})).json()
        bob_cookies = dict(bob.cookies)
        admin = dict(old.client.cookies)

    printed = await stopped.access("deactivate", "bob", "Carol")

    async with stopped.start() as new:
        new.client.cookies.update(bob_cookies)
        session = await new.client.get("/api/v1/me")
        new.client.cookies.clear()
        signed_in = await new.client.post(
            "/auth/sign-in", json={"username": "bob", "password": PASSWORD}
        )
        async with worker_client(new, worker_token["token"]) as worker:
            hello = await worker.post("/worker/hello", json=HELLO)
        new.client.cookies.update(admin)
        users = (await new.client.get("/api/v1/users")).json()["items"]
        log = (await new.client.get("/api/v1/audit")).json()["items"]

    assert printed == "Deactivated bob and carol.\n"
    assert session.status_code == HTTPStatus.UNAUTHORIZED
    assert signed_in.json()["type"] == "account-deactivated"
    assert (hello.status_code, hello.json()["type"]) == (HTTPStatus.UNAUTHORIZED, "token-revoked")
    assert {u["username"]: u["status"] for u in users} == {
        "ada": "active",
        "bob": "deactivated",
        "carol": "deactivated",
    }
    assert [(e["action"], e["actor"], e["subject_label"]) for e in log[:2]] == [
        ("user.deactivated", None, "carol"),
        ("user.deactivated", None, "bob"),
    ]


@pytest.mark.parametrize(
    ("usernames", "error"),
    [
        (["bob", "ada"], "no active admin"),
        (["bob", "nobody"], "There is no account called nobody"),
    ],
    ids=["last admin", "unknown account"],
)
async def test_deactivate_changes_nothing_when_it_cant_do_it_all(
    stopped: Stopped, usernames: list[str], error: str
) -> None:
    async with stopped.start() as old:
        await old.create_first_admin()
        bob = await old.join("bob")
        bob_cookies = dict(bob.cookies)

    printed = await stopped.access_fails("deactivate", *usernames)

    async with stopped.start() as new:
        new.client.cookies.update(bob_cookies)
        me = await new.client.get("/api/v1/me")

    assert error in printed
    assert me.status_code == HTTPStatus.OK


async def test_replace_secret_ends_everything_the_old_secret_vouched_for(stopped: Stopped) -> None:
    """Sessions, tokens and links are stored as keyed hashes, and GitHub sign-in's
    cookies are signed, all with the session secret: after it is replaced, none of them
    work, and the rows say so. Passwords still sign in."""
    async with stopped.start() as old:
        password = await old.create_first_admin()
        await old.enable_github()
        bob = await old.join("bob")
        worker_token = (await bob.post("/api/v1/worker-tokens", json={"label": "lab"})).json()
        invite = await old.invite()
        midway = await old.browser()
        start = await midway.get("/auth/github/start")
        callback = old.github.authorize(start.headers["location"], "eve")
        flow_cookies, bob_cookies = dict(midway.cookies), dict(bob.cookies)

    printed = await stopped.access("replace-secret")

    async with stopped.start() as new:
        new.client.cookies.update(flow_cookies)
        landed = (await new.client.get(callback)).headers["location"]
        new.client.cookies.clear()
        new.client.cookies.update(bob_cookies)
        session = await new.client.get("/api/v1/me")
        async with worker_client(new, worker_token["token"]) as worker:
            hello = await worker.post("/worker/hello", json=HELLO)
        joined = await new.client.post(
            "/auth/register", json={"username": "eve", "password": PASSWORD, "invite": invite}
        )
        new.client.cookies.clear()
        signed_in = await new.client.post(
            "/auth/sign-in", json={"username": "bob", "password": PASSWORD}
        )
        tokens = (await new.client.get("/api/v1/worker-tokens")).json()["items"]
        new.client.cookies.clear()
        await new.client.post("/auth/sign-in", json={"username": "ada", "password": password})
        log = (await new.client.get("/api/v1/audit")).json()["items"]

    assert {"instance.secret_replaced", "instance.sessions_ended"} <= {e["action"] for e in log}
    assert printed == (
        "Replaced the session secret.\n"
        "Ended 2 sessions.\n"
        "Revoked 0 API tokens and 1 worker token.\n"
        "Revoked 1 Invite and 0 password-reset links.\n"
    )
    assert landed == "/sign-in?github_error=github-state-invalid"
    assert session.status_code == HTTPStatus.UNAUTHORIZED
    assert (hello.status_code, hello.json()["type"]) == (HTTPStatus.UNAUTHORIZED, "token-revoked")
    assert joined.json()["type"] == "invite-invalid"
    assert signed_in.status_code == HTTPStatus.OK
    assert tokens == []


async def test_report_shows_who_has_access_and_how(stopped: Stopped) -> None:
    """Sorted and free of the time it runs, so two reports diff cleanly: one taken
    before a restore against one after shows what the restore brought back."""
    async with stopped.start() as old:
        await old.create_first_admin()
        await old.enable_github()
        await old.github_link(old.client, "ada-gh")
        bob = await old.join("bob")
        await old.open_registration()
        carol = await old.browser()
        await carol.post("/auth/register", json={"username": "carol", "password": PASSWORD})
        old.clock.advance(timedelta(hours=1))
        await bob.post("/api/v1/worker-tokens", json={"label": "lab"})
        await bob.post("/api/v1/api-tokens", json={"label": "ci", "scope": "read"})
        gone = (await bob.post("/api/v1/api-tokens", json={"label": "old", "scope": "read"})).json()
        await bob.delete(f"/api/v1/api-tokens/{gone['id']}")
        await old.invite("approver")
        await old.client.post("/api/v1/users/bob/password-reset")

    printed = await stopped.access("report")

    assert printed == (
        "Latest audit entry: 2026-01-01 13:00 UTC\n"
        "First-admin setup link: none\n"
        "\n"
        "Accounts\n"
        "  ada: admin, active, password and GitHub ada-gh, 1 session\n"
        "  bob: member, active, password, 1 session\n"
        "  carol: member, pending, password, 1 session\n"
        "\n"
        "API tokens not revoked\n"
        '  bob "ci": read, expires 2026-04-01 13:00 UTC, made 2026-01-01 13:00 UTC\n'
        "\n"
        "Worker tokens not revoked\n"
        '  bob "lab": made 2026-01-01 13:00 UTC\n'
        "\n"
        "Unused Invites\n"
        "  approver, by ada, expires 2026-01-08 13:00 UTC\n"
        "\n"
        "Password-reset links\n"
        "  bob, by ada, expires 2026-01-02 13:00 UTC\n"
    )


async def test_report_on_an_instance_nobody_has_set_up(stopped: Stopped) -> None:
    async with stopped.start():
        pass

    printed = await stopped.access("report")

    assert printed == (
        "Latest audit entry: none\n"
        "First-admin setup link: waiting to be used\n"
        "\n"
        "Accounts\n"
        "  none\n"
        "\n"
        "API tokens not revoked\n"
        "  none\n"
        "\n"
        "Worker tokens not revoked\n"
        "  none\n"
        "\n"
        "Unused Invites\n"
        "  none\n"
        "\n"
        "Password-reset links\n"
        "  none\n"
    )


async def test_the_runbook_takes_back_access_a_restore_to_an_earlier_point_brought_back(
    stopped: Stopped,
) -> None:
    """docs/deploy.md's recovery to an earlier point in time: a report before the
    restore and one after show what came back, and the commands take it away before
    the instance starts again."""
    async with stopped.start() as old:
        await old.create_first_admin()
        bob = await old.join("bob")
        bob_cookies, admin = dict(bob.cookies), dict(old.client.cookies)
    snapshot = await plyforge(
        "backup", database_url=stopped.url, data_dir=stopped.data_dir, pg_tools=stopped.pg_tools
    )
    assert snapshot.returncode == 0, snapshot.stderr.decode()
    async with stopped.start() as old:
        old.client.cookies.update(admin)
        deactivated = await old.client.patch("/api/v1/users/bob", json={"status": "deactivated"})
        assert deactivated.status_code == HTTPStatus.OK, deactivated.text
    before = await stopped.access("report")

    restored = await plyforge(
        "restore",
        database_url=stopped.url,
        data_dir=stopped.data_dir,
        pg_tools=stopped.pg_tools,
        stdin=snapshot.stdout,
    )
    assert restored.returncode == 0, restored.stderr.decode()
    after = await stopped.access("report")
    await stopped.access("deactivate", "bob")
    await stopped.access("sign-out")

    async with stopped.start() as new:
        new.client.cookies.update(bob_cookies)
        session = await new.client.get("/api/v1/me")
        new.client.cookies.clear()
        signed_in = await new.client.post(
            "/auth/sign-in", json={"username": "bob", "password": PASSWORD}
        )

    changed = set(after.splitlines()) ^ set(before.splitlines())
    assert "  bob: member, active, password, 1 session" in changed
    assert "  bob: member, deactivated, password, 0 sessions" in changed
    assert session.status_code == HTTPStatus.UNAUTHORIZED
    assert signed_in.json()["type"] == "account-deactivated"


async def test_access_refuses_a_database_this_version_hasnt_migrated(
    stopped: Stopped, new_database: NewDatabase
) -> None:
    """As after loading a pre-upgrade dump, before the older release is running."""
    stopped.url = await new_database()

    error = await stopped.access_fails("report")

    assert "but this version of Plyforge expects" in error
