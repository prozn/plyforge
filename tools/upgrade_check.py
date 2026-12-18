"""The upgrade test's two halves: data an earlier release writes, and the checks that the
release being tested still serves it. `just upgrade-test` runs the earlier image, seeds
it, swaps in the new image and verifies.

    python tools/upgrade_check.py seed URL SETUP_LINK REPO_URL STATE_FILE
    python tools/upgrade_check.py verify URL STATE_FILE

Seeding goes through the earlier release's API, so it asks only for what every release
since 1.0 offers: the first admin, an Engine, a test and a worker token. The state file
carries what was seeded, and the admin's session cookie, to the verify step.
"""

import sys
from pathlib import Path

import httpx2
from live_instance import InstanceError, LiveInstance, wait_until_healthy
from pydantic import BaseModel

ENGINE_NAME = "Upgrade stub"


class SeedError(Exception):
    """The upgraded instance lost or changed what the earlier release stored."""


class Seeded(BaseModel):
    engine: str
    test_id: int
    test_games: int
    session_cookies: dict[str, str]


def seed(url: str, setup_link: str, repo_url: str) -> Seeded:
    """Store an admin, an Engine, a pending Fixed-games test and a worker token."""
    with LiveInstance(url) as instance:
        instance.set_up(setup_link)
        engine = instance.register_engine(
            {"name": ENGINE_NAME, "repo_url": repo_url, "build_dir": "src"}
        )
        side = {"engine": engine.slug, "ref": "main"}
        games = 100
        test_id = instance.create_test(
            {"dev": side, "base": side, "overrides": {"tc": "10+0.1", "games": games}}
        )
        instance.worker_token("upgrade")
        cookies = dict(instance.http.cookies.items())
    return Seeded(engine=engine.slug, test_id=test_id, test_games=games, session_cookies=cookies)


def verify(url: str, seeded: Seeded) -> None:
    """Check that the session the earlier release started still signs the admin in, that
    the password still does, and that the Engine and the test are as they were stored."""
    wait_until_healthy(url)
    with LiveInstance(url) as instance:
        instance.http.cookies.update(seeded.session_cookies)
        _check_seeded(instance, seeded)
    with LiveInstance(url) as instance:
        instance.sign_in()
        _check_seeded(instance, seeded)


def _check_seeded(instance: LiveInstance, seeded: Seeded) -> None:
    engine = instance.engine(seeded.engine)
    if engine.name != ENGINE_NAME:
        raise SeedError(f"the Engine is called {engine.name!r}, not {ENGINE_NAME!r}")
    test = instance.test(seeded.test_id)
    if (test.state, test.games, test.results.games) != ("pending", seeded.test_games, 0):
        raise SeedError(f"the test changed in the upgrade: {test.model_dump()}")


def main(argv: list[str]) -> int:
    try:
        match argv:
            case ["seed", url, setup_link, repo_url, state]:
                Path(state).write_text(seed(url, setup_link, repo_url).model_dump_json())
            case ["verify", url, state]:
                verify(url, Seeded.model_validate_json(Path(state).read_text()))
                print("Upgrade test passed.")
            case _:
                print(__doc__, file=sys.stderr)
                return 2
    except (SeedError, InstanceError, httpx2.HTTPError) as error:
        print(f"Upgrade test failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
