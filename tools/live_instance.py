"""A client for an instance running as its image, for `just smoke` and `just upgrade-test`.

It signs in as a browser does, with the session cookie and the CSRF header, and fails
loudly on any reply that isn't a success. Replies are read into the small models here,
which name only the fields these checks use, so they read an earlier version's replies
too.
"""

import time
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import httpx2
from pydantic import BaseModel

if TYPE_CHECKING:
    from collections.abc import Mapping

ADMIN = {"username": "admin", "password": "release-check-password-not-secret"}
CSRF = {"X-Plyforge-CSRF": "1"}


class InstanceError(Exception):
    """A reply that wasn't a success, or an instance that didn't come up."""


class Account(BaseModel):
    username: str


class CreatedTest(BaseModel):
    id: int


class Engine(BaseModel):
    slug: str
    name: str


class NewWorkerToken(BaseModel):
    token: str


class Results(BaseModel):
    games: int
    wins: int
    losses: int
    draws: int
    pentanomial: list[int]


class Endings(BaseModel):
    normal: int
    adjudication: int
    time_forfeit: int
    illegal_move: int
    disconnect: int
    stall: int


class Test(BaseModel):
    __test__ = False  # not a pytest class

    id: int
    state: str
    games: int | None
    build_failing: bool
    results: Results
    endings: Endings


class LiveInstance:
    """A browser's session with the instance at `url`."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.http = httpx2.Client(base_url=url, headers=CSRF, timeout=60)

    def __enter__(self) -> LiveInstance:
        return self

    def __exit__(self, *_: object) -> None:
        self.http.close()

    def request[M: BaseModel](
        self, method: str, path: str, model: type[M], json: object = None
    ) -> M:
        """The reply to a request, read as `model`."""
        reply = self.http.request(method, path, json=json)
        if not reply.is_success:
            raise InstanceError(f"{method} {path}: {reply.status_code} {reply.text}")
        return model.model_validate_json(reply.content)

    def set_up(self, setup_link: str) -> None:
        """Create the first admin through the one-time link the first start printed."""
        token = parse_qs(urlsplit(setup_link).query)["token"][0]
        self.request("POST", "/auth/setup", Account, {"token": token, **ADMIN})

    def sign_in(self) -> None:
        self.request("POST", "/auth/sign-in", Account, ADMIN)

    def worker_token(self, label: str) -> str:
        path = "/api/v1/worker-tokens"
        return self.request("POST", path, NewWorkerToken, {"label": label}).token

    def register_engine(self, engine: Mapping[str, object]) -> Engine:
        return self.request("POST", "/api/v1/engines", Engine, engine)

    def engine(self, slug: str) -> Engine:
        return self.request("GET", f"/api/v1/engines/{slug}", Engine)

    def create_test(self, draft: Mapping[str, object]) -> int:
        return self.request("POST", "/api/v1/tests", CreatedTest, draft).id

    def test(self, test_id: int) -> Test:
        return self.request("GET", f"/api/v1/tests/{test_id}", Test)


def wait_until_healthy(url: str, timeout: float = 120) -> None:
    """Wait for `/healthz` to answer, as after the instance's container restarts."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx2.get(f"{url}/healthz", timeout=5).is_success:
                return
        except httpx2.TransportError:
            pass
        time.sleep(1)
    raise InstanceError(f"{url} didn't become healthy in {timeout:.0f} s")
