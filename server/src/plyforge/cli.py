"""The `plyforge` command."""

import argparse
import json
import logging
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from plyforge import access


def main() -> None:
    parser = argparse.ArgumentParser(prog="plyforge")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="run the instance")
    commands.add_parser("openapi", help="print the public API schema as JSON")
    backup = commands.add_parser(
        "backup",
        help="write a backup of the database and /data to standard output",
        description="Write one tar archive of the instance's database and /data to "
        "standard output, for example: docker compose exec -T app plyforge backup > "
        "plyforge.tar",
    )
    backup.add_argument(
        "--no-pgns", action="store_true", help="leave out Saved PGNs, to keep the backup small"
    )
    backup.add_argument(
        "--with-training-data",
        action="store_true",
        help="include Datagen runs' Training data, which can be many GB. Restoring a backup "
        "without it marks theirs deleted and cancels the runs still going that had some",
    )
    commands.add_parser(
        "restore",
        help="replace the instance with a backup read from standard input",
        description="Replace the instance's database and /data with a backup read from "
        "standard input. Stop the instance first, for example: docker compose stop app && "
        "docker compose run --rm -T app plyforge restore < plyforge.tar",
    )
    _add_access(commands)
    args = parser.parse_args()
    match args.command:
        case "serve":
            serve()
        case "openapi":
            print_openapi()
        case "backup":
            backup_instance(with_pgns=not args.no_pgns, with_training_data=args.with_training_data)
        case "restore":
            restore_instance()
        case "access":
            access_command(args)


def serve() -> None:
    import uvicorn  # noqa: PLC0415  # keep `plyforge openapi` light

    from plyforge.app import create_app  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.settings import Settings  # noqa: PLC0415  # imported only by the command that needs it

    logging.basicConfig(
        stream=sys.stdout,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = Settings()  # filled from PLYFORGE_* variables
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_config=None,
        proxy_headers=False,
    )


def print_openapi() -> None:
    """Dump the schema without a database, for the generated-client drift check."""
    from plyforge.app import create_app  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.settings import Settings  # noqa: PLC0415  # imported only by the command that needs it

    app = create_app(Settings(url="http://localhost"))
    sys.stdout.write(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n")


def backup_instance(*, with_pgns: bool, with_training_data: bool) -> None:
    """The archive goes to standard output, so everything else goes to standard error."""
    from plyforge import backups  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.clock import SystemClock  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.settings import Settings  # noqa: PLC0415  # imported only by the command that needs it

    _log_to_stderr()
    if sys.stdout.isatty():
        sys.exit("plyforge backup writes the archive to standard output: redirect it to a file.")
    try:
        backups.backup(
            Settings(),
            sys.stdout.buffer,
            SystemClock().now(),
            with_pgns=with_pgns,
            with_training_data=with_training_data,
        )
    except backups.PgToolFailed as error:
        sys.exit(f"The backup failed. {error}")
    sys.stdout.buffer.flush()


def restore_instance() -> None:
    from plyforge import backups  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.clock import SystemClock  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.settings import Settings  # noqa: PLC0415  # imported only by the command that needs it

    _log_to_stderr()
    if sys.stdin.isatty():
        sys.exit("plyforge restore reads the archive from standard input: redirect it from a file.")
    try:
        backups.restore(Settings(), sys.stdin.buffer, SystemClock().now())
    except backups.CannotRestore as error:
        sys.exit(f"Nothing was restored. {error}")
    logging.getLogger("plyforge").info("Restored the backup; start the instance again")


def _add_access(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    access = commands.add_parser(
        "access",
        help="check and take back access, as after restoring an older backup",
        description="Check and take back access with the instance stopped, for example "
        "after restoring a backup from an earlier point in time. Run them in a one-off "
        "container: docker compose run --rm app plyforge access report",
    )
    actions = access.add_subparsers(dest="action", required=True)
    actions.add_parser(
        "report",
        help="show who can get in, and how",
        description="Show accounts with their roles, statuses, sign-in methods and "
        "sessions, then the API and worker tokens, Invites and password-reset links that "
        "work. Changes nothing. Two reports diff cleanly.",
    )
    actions.add_parser(
        "sign-out",
        help="end every session",
        description="End every session, so everyone signs in again.",
    )
    actions.add_parser(
        "revoke-tokens",
        help="revoke every API and worker token",
        description="Revoke every API token and worker token. Members make new ones, and "
        "give their workers the new worker tokens.",
    )
    actions.add_parser(
        "revoke-links",
        help="stop every unused Invite and password-reset link",
        description="Stop every unused Invite and password-reset link. Admins make new "
        "ones for whoever still needs them.",
    )
    deactivate = actions.add_parser(
        "deactivate",
        help="deactivate accounts",
        description="Deactivate accounts, as an admin does: their sessions end and their "
        "tokens are revoked. The instance always keeps an active admin.",
    )
    deactivate.add_argument("usernames", nargs="+", metavar="USERNAME")
    actions.add_parser(
        "replace-secret",
        help="replace the session secret, for an exposed backup",
        description="Give the instance a new session secret, for when a copy of the old "
        "one may be in the wrong hands, as when a backup was exposed. Every session, token "
        "and link the old one vouched for stops working, so this also does sign-out, "
        "revoke-tokens and revoke-links. Passwords still sign in.",
    )


def access_command(args: argparse.Namespace) -> None:
    import anyio  # noqa: PLC0415  # imported only by the command that needs it

    from plyforge import access  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.clock import SystemClock  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.db import Database  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.settings import Settings  # noqa: PLC0415  # imported only by the command that needs it

    settings = Settings()

    async def run() -> str:
        database = Database.connect(settings.database_url)
        now = SystemClock().now()
        try:
            async with database.session() as db:
                match args.action:
                    case "report":
                        return await access.report(db)
                    case "sign-out":
                        return _ended(await access.sign_out_everyone(db, now))
                    case "revoke-tokens":
                        return _revoked(await access.revoke_all_tokens(db, now))
                    case "revoke-links":
                        return _revoked_links(await access.revoke_links(db, now))
                    case "replace-secret":
                        replaced = await access.replace_secret(db, now)
                        return "\n".join(
                            [
                                "Replaced the session secret.",
                                _ended(replaced.sessions),
                                _revoked(replaced.tokens),
                                _revoked_links(replaced.links),
                            ]
                        )
                    case "deactivate":
                        names = await access.deactivate(db, now, args.usernames)
                        return f"Deactivated {_listed(names)}." if names else "Nothing to do."
                    case _:
                        raise AssertionError(args.action)
        finally:
            await database.dispose()

    try:
        access.check_schema(settings.database_url)
        sys.stdout.write(anyio.run(run) + "\n")
    except access.Refused as error:
        sys.exit(f"Nothing was changed. {error}")


def _ended(sessions: int) -> str:
    return f"Ended {_count(sessions, 'session')}."


def _revoked(revoked: access.RevokedTokens) -> str:
    api, worker = (
        _count(revoked.api_tokens, "API token"),
        _count(revoked.worker_tokens, "worker token"),
    )
    return f"Revoked {api} and {worker}."


def _revoked_links(revoked: access.RevokedLinks) -> str:
    invites = _count(revoked.invites, "Invite")
    resets = _count(revoked.password_resets, "password-reset link")
    return f"Revoked {invites} and {resets}."


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _log_to_stderr() -> None:
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
