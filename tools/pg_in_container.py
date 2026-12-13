"""Run a Postgres client tool, such as `pg_dump`, inside a Postgres container.

    python tools/pg_in_container.py CONTAINER pg_dump --dbname=postgresql://u@localhost:55432/db

The tests' Postgres runs in Docker and the host may have no client tools, or ones of
another major version. The instance runs `pg_dump` and `pg_restore` from its
`pg_bin_dir`; the tests point that at scripts that call this, so the real tools of
the server's own version do the work. The `--dbname` URL names the server as the host
sees it, so its host and port become the container's own network address, where the
password is checked as for any remote client (the image trusts loopback connections).
Standard input and output pass through, and `PGPASSWORD` too.
"""

import os
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit

DBNAME = "--dbname="
NETWORK_ADDRESSES = "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}"


def address(container: str) -> str:
    """The container's IP address on its network."""
    found = subprocess.run(  # noqa: S603  # the test harness's own container
        ["docker", "inspect", "--format", NETWORK_ADDRESSES, container],  # noqa: S607  # resolved from PATH like any docker CLI call
        capture_output=True,
        text=True,
        check=True,
    )
    return found.stdout.split()[0]


def inside(url: str, host: str) -> str:
    """The URL as seen from inside the container: the same user, password, database and
    options, on `host`."""
    parts = urlsplit(url)
    user = parts.netloc.rpartition("@")[0]
    netloc = f"{user}@{host}:5432" if user else f"{host}:5432"
    return urlunsplit(parts._replace(netloc=netloc))


def main() -> None:
    container, tool, *args = sys.argv[1:]
    host = address(container)
    args = [
        DBNAME + inside(arg.removeprefix(DBNAME), host) if arg.startswith(DBNAME) else arg
        for arg in args
    ]
    command = ["docker", "exec", "--interactive"]
    if "PGPASSWORD" in os.environ:
        command += ["--env", "PGPASSWORD"]
    result = subprocess.run([*command, container, tool, *args], check=False)  # noqa: S603  # the test harness's own arguments
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
