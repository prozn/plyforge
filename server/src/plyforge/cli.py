"""The `plyforge` command."""

import argparse
import json
import logging
import sys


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
    commands.add_parser(
        "restore",
        help="replace the instance with a backup read from standard input",
        description="Replace the instance's database and /data with a backup read from "
        "standard input. Stop the instance first, for example: docker compose stop app && "
        "docker compose run --rm -T app plyforge restore < plyforge.tar",
    )
    args = parser.parse_args()
    match args.command:
        case "serve":
            serve()
        case "openapi":
            print_openapi()
        case "backup":
            backup_instance(with_pgns=not args.no_pgns)
        case "restore":
            restore_instance()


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


def backup_instance(*, with_pgns: bool) -> None:
    """The archive goes to standard output, so everything else goes to standard error."""
    from plyforge import backups  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.clock import SystemClock  # noqa: PLC0415  # imported only by the command that needs it
    from plyforge.settings import Settings  # noqa: PLC0415  # imported only by the command that needs it

    _log_to_stderr()
    if sys.stdout.isatty():
        sys.exit("plyforge backup writes the archive to standard output: redirect it to a file.")
    try:
        backups.backup(Settings(), sys.stdout.buffer, SystemClock().now(), with_pgns=with_pgns)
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


def _log_to_stderr() -> None:
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
