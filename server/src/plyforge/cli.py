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
    args = parser.parse_args()
    match args.command:
        case "serve":
            serve()
        case "openapi":
            print_openapi()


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
