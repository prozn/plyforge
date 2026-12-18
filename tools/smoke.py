"""The smoke test: a real engine plays real fastchess games through a real worker
against the instance's image. `just smoke` starts the image and runs this.

    python tools/smoke.py URL SETUP_LINK

It sets up the instance, registers Mudskipper (a small Rust engine) at two pinned
commits, starts a Fixed-games test between them, and runs this checkout's worker until
the test finishes. The worker downloads its pinned fastchess, and the build fetches
Mudskipper's network and pinned Rust toolchain, so this needs the network, rustup,
make and git.
"""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from live_instance import InstanceError, LiveInstance, Test

ENGINE = {
    "name": "Mudskipper",
    "repo_url": "https://github.com/prozn/mudskipper",
    "compilers": [{"compiler": "rust"}],
    # Its makefile fetches the network that network.txt names.
    "network_make_variable": None,
}
# Two commits whose `Bench:` lines the worker checks its builds against.
DEV = "49cea4fbfe92d866e511cbebb1c180bd8f62fdac"
BASE = "6dcf69eebb451950285bfa4e0bfc4f2c1577f2fa"
GAMES = 8
# At the Engine's Reference NPS of 1M; a runner's worker plays it scaled to its speed.
TC = "8+0.08"
# Builds of both sides, a fastchess download and the games, on a small runner.
TIMEOUT_SECONDS = 15 * 60


class SmokeError(Exception):
    """The smoke test failed."""


def play(url: str, setup_link: str) -> Test:
    """Run the smoke test against the instance at `url`, and return the finished test."""
    with LiveInstance(url) as instance:
        instance.set_up(setup_link)
        engine = instance.register_engine(ENGINE)
        side = {"engine": engine.slug}
        test_id = instance.create_test(
            {
                "dev": {**side, "ref": DEV},
                "base": {**side, "ref": BASE},
                "overrides": {"tc": TC, "games": GAMES},
            }
        )
        token = instance.worker_token("smoke")
        with tempfile.TemporaryDirectory() as home:
            worker = _worker(url, token, Path(home))
            try:
                return _wait_for_finish(instance, test_id, worker)
            finally:
                _stop(worker)


def _worker(url: str, token: str, home: Path) -> subprocess.Popen[bytes]:
    """This checkout's worker, logging to this process's output."""
    command = [
        "plyforge-worker",
        *("--url", url, "--token", token, "--home", str(home)),
        *("--name", "smoke", "--no-auto-update"),
    ]
    # In its home, where fastchess's autosaved config.json lands rather than the checkout.
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    return subprocess.Popen(command, cwd=home, env=env)  # noqa: S603  # our own worker


def _stop(worker: subprocess.Popen[bytes]) -> None:
    worker.terminate()
    try:
        worker.wait(timeout=30)
    except subprocess.TimeoutExpired:
        worker.kill()
        worker.wait()


def _wait_for_finish(instance: LiveInstance, test_id: int, worker: subprocess.Popen[bytes]) -> Test:
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        test = instance.test(test_id)
        if test.state == "finished":
            return test
        if test.build_failing:
            raise SmokeError(f"a build of test {test_id} failed: see the worker's log above")
        if (status := worker.poll()) is not None:
            raise SmokeError(f"the worker exited with status {status}")
        time.sleep(5)
    raise SmokeError(f"test {test_id} didn't finish in {TIMEOUT_SECONDS} s")


def check(test: Test) -> None:
    """Fail unless every game was played and ended as a game should: no crash, stall or
    illegal move. Time forfeits are allowed, since a busy runner can lose on time."""
    endings = test.endings
    print(f"Results: {test.results.model_dump()}")
    print(f"Endings: {endings.model_dump()}")
    if test.results.games != GAMES:
        raise SmokeError(f"played {test.results.games} games, not {GAMES}")
    if endings.illegal_move or endings.disconnect or endings.stall:
        raise SmokeError("a game ended in an illegal move, a crash or a stall")


def main(argv: list[str]) -> int:
    match argv:
        case [url, setup_link]:
            try:
                check(play(url, setup_link))
            except (SmokeError, InstanceError) as error:
                print(f"Smoke test failed: {error}", file=sys.stderr)
                return 1
            print("Smoke test passed.")
            return 0
        case _:
            print("usage: smoke.py URL SETUP_LINK", file=sys.stderr)
            return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
