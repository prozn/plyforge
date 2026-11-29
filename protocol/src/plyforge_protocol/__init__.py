"""The shared contract between a Plyforge instance and its workers.

The worker protocol is plain JSON over HTTP(S), and the worker makes every call:

1. `POST /worker/hello` with a `Hello`; the reply is a `Welcome`.
2. `POST /worker/batch`; the reply is a `BatchOffer`, holding a `Batch` or a `retry_after`.
3. `POST /worker/batch/{id}/report` with a cumulative `Report`; the reply is a `ReportReply`.

Every call carries `Authorization: Bearer <worker token>` plus the `WORKER_ID_HEADER`
and `PROTOCOL_VERSION_HEADER` headers. Errors are RFC 9457 problem details whose
`type` is one of `ProblemType`. Every wait is a relative duration in seconds, never a
wall-clock time.
"""

import enum
from importlib.metadata import version
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

__version__ = version("plyforge-protocol")

# Bumped for every change to the worker protocol that an older worker can't follow.
PROTOCOL_VERSION = 1

WORKER_ID_HEADER = "X-Plyforge-Worker-Id"
PROTOCOL_VERSION_HEADER = "X-Plyforge-Protocol-Version"
WORKER_TOKEN_PREFIX = "plfw_"  # noqa: S105  # a public prefix, not a secret


class ProblemType(enum.StrEnum):
    """The `type` of a problem-details reply that a worker acts on."""

    UPGRADE_REQUIRED = "upgrade-required"
    TOKEN_REVOKED = "token-revoked"  # noqa: S105  # a problem type, not a secret
    HELLO_REQUIRED = "hello-required"
    BATCH_NOT_FOUND = "batch-not-found"
    REPORT_INVALID = "report-invalid"
    WORKER_ID_MISSING = "worker-id-missing"


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Count = Annotated[int, Field(ge=0)]


def _inside_the_repo(path: str) -> str:
    if path != "." and any(part in {"", ".", ".."} for part in path.split("/")):
        raise ValueError("must be a directory inside the repository, with no . or .. parts")
    return path


# A directory relative to an Engine's repository root, such as `src` or `.`.
BuildDir = Annotated[
    str,
    Field(min_length=1, max_length=255, pattern=r"^[\w./-]+$"),
    AfterValidator(_inside_the_repo),
]


class Capabilities(Message):
    """What the worker can do. Later protocol versions add the toolchain and CPU flags."""

    os: str
    arch: str
    threads: Annotated[int, Field(ge=1)]


class Hello(Message):
    """Sent at startup and whenever the Capabilities change."""

    name: Annotated[str, Field(min_length=1, max_length=100)]
    version: str
    capabilities: Capabilities


class Welcome(Message):
    server_version: str
    protocol_version: int
    # How long to wait before asking again when there's no work.
    retry_after: float


class BuildSpec(Message):
    """How to build one side of a test."""

    engine: str
    repo_url: str
    # The Revision as the test's author typed it, and the commit it was pinned to.
    ref: str
    sha: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    build_dir: BuildDir


class Batch(Message):
    """A run of game pairs from one test, leased to one worker."""

    id: int
    test_id: int
    pair_start: Count
    pair_count: Annotated[int, Field(ge=1)]
    # Games played at once, from the worker's threads and the test's threads per game.
    concurrency: Annotated[int, Field(ge=1)]
    # A fastchess time control, such as `10+0.1`.
    tc: str
    dev: BuildSpec
    base: BuildSpec
    lease_seconds: float


class BatchOffer(Message):
    """A Batch to play, or how long to wait before asking again."""

    batch: Batch | None = None
    retry_after: float | None = None


class Termination(enum.StrEnum):
    """How a game ended: fastchess's `termination` enum."""

    NORMAL = "normal"
    ADJUDICATION = "adjudication"
    TIME_FORFEIT = "time_forfeit"
    ILLEGAL_MOVE = "illegal_move"
    DISCONNECT = "disconnect"
    STALL = "stall"
    INTERRUPTED = "interrupted"


class Report(Message):
    """Cumulative totals for a Batch, from Dev's point of view.

    The server replaces the Batch's previous report, so sending it twice counts once.
    """

    # Finished pairs by Dev's points in the pair: [0, 0.5, 1, 1.5, 2], so LL, LD,
    # WL+DD, WD and WW.
    pentanomial: Annotated[list[Count], Field(min_length=5, max_length=5)]
    wins: Count
    losses: Count
    draws: Count
    endings: dict[Termination, Count] = Field(default_factory=dict)


class ReportReply(Message):
    action: Literal["continue", "stop"]
    lease_seconds: float


__all__ = [
    "PROTOCOL_VERSION",
    "PROTOCOL_VERSION_HEADER",
    "WORKER_ID_HEADER",
    "WORKER_TOKEN_PREFIX",
    "Batch",
    "BatchOffer",
    "BuildDir",
    "BuildSpec",
    "Capabilities",
    "Hello",
    "ProblemType",
    "Report",
    "ReportReply",
    "Termination",
    "Welcome",
]
