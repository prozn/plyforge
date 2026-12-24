"""The shared contract between a Plyforge instance and its workers.

The worker protocol is plain JSON over HTTP(S), and the worker makes every call:

1. `POST /worker/hello` with a `Hello`; the reply is a `Welcome`. Saying hello again
   counts as a restart: it clears every Block the worker had.
2. `POST /worker/batch` with a `BatchRequest` naming the CPUs no Lane is playing on
   and the Batches the others play; the reply is a `BatchOffer`, holding
   a `Batch` or a `retry_after`. See "Lanes" below.
   Before building, fetch each of the Batch's `files` the worker doesn't have from
   `GET /worker/files/{sha256}`. The instance sends the file gzip-encoded when the
   request accepts gzip, and honours one `Range` such as `bytes=1024-`. A range is
   always of the file's own bytes and its reply never gzip-encoded, so a worker resumes
   from the bytes it has written, however the earlier reply was encoded. Every reply
   carries the file's size in `FILE_SIZE_HEADER`; a range that starts past the end, or
   isn't one range of bytes, gets `range-not-satisfiable`. A transfer
   that breaks off, or an instance that is busy or out of reach, it retries with
   backoff while the Batch's reports keep its lease. A file whose SHA-256 doesn't
   match, or that the instance answers with `file-not-found`, it tries once more, then
   sends a `FileFailure` to `POST /worker/batch/{id}/failure`: like a failed build,
   that Blocks it from the test and the reply is a `StopBatch`. A side whose
   `BuildSpec` names a `network` builds with its `make_variable` set to the absolute
   path of that Network in the worker's file cache.
3. `POST /worker/batch/{id}/bench` with a `BenchReport` holding one result per game
   slot of the Batch, once both engines are built, or a `BenchFailure` when a bench
   failed. The reply is a `BenchReply`: `PlayBatch` with the time control scaled to the
   worker's speed, or `StopBatch` because it is now Blocked from the test or the test
   is paused or ended.
   If building an engine fails instead, `POST /worker/batch/{id}/failure` with a
   `BuildFailure` holding the end of the build log; the reply is a `StopBatch`. The
   worker is Blocked from the test, and never retries the build on its own. This call
   works even after the Batch's lease ran out, since a build may outlast it.
4. `POST /worker/batch/{id}/report` with a cumulative `Report`; the reply is a `ReportReply`.
   A report may finish pairs only once the Batch is benched; until then, reports that
   finish none keep its lease alive while the engines build.
   Every report extends the Batch's lease by `lease_seconds`. Once a lease runs out,
   the pairs not yet reported finished go back to the test and further reports get
   `lease-expired`. Retry a report that got no answer: replaying it counts once.
   The reply says `stop` once the test is paused, finished or cancelled: stop
   fastchess. The pairs reported so far are kept, and count in the results unless an
   SPRT verdict froze them first. A deleted test's Batches answer
   `batch-not-found`.
5. `PUT /worker/batch/{id}/pgn` with a raw `application/gzip` body, for a Batch whose
   test saves PGNs (`save_pgns`), once its final report is in: the games of the pairs
   the instance accepted as finished, and no others. When the final report is refused,
   as when the test was paused, send the games of the pairs earlier reports finished.
   The reply is 204. Sending it again replaces
   what was sent. Retry it in the background, while other Batches play, for as long
   as the instance is busy or out of reach; a lost upload only leaves a gap in the
   test's PGNs, since results never depend on them. A body that isn't gzip, or holds
   other than two games per reported pair, gets `pgn-invalid`, and one over 256 MB
   `pgn-too-large`; a Batch with no pairs reported gets `pairs-not-reported`; a test
   that doesn't save PGNs, or whose PGNs were deleted, gets `pgns-not-saved` or
   `pgns-deleted`.

**Datagen Batches.** A `BatchOffer` may hold a `DatagenBatch` instead of a `Batch`: Chunks
of a Datagen run, on every CPU the worker has. Fetch its `files` and make its one `build` as
for a Test, bench it, then have each thread play the leased Chunks one at a time, each by
running `command` (`plyforge_protocol.datagen`) for `games_per_chunk` games from the Chunk's
seed:
- `POST /worker/batch/{id}/bench` with a `DatagenBench`, the engine's bench on every thread
  of the Lane at once, before any Chunk is played. A bench that doesn't match the run's
  Blocks the worker from the run, and the reply says `stop`.
- `POST /worker/batch/{id}/failure` with a `DatagenFailure`, when the engine doesn't build,
  its bench fails, or its datagen exits with another status than 0 or writes no file; or
  with a `FileFailure`, as for a Test. It Blocks the worker from the run, even once the
  lease ran out, and the reply is a `StopBatch`. Retry it until it is answered.

- `PUT /worker/batch/{id}/chunks/{index}`, with a raw `application/octet-stream` body, sends
  each Chunk's viriformat file as soon as it is finished. That request is what counts the
  Chunk. A body that isn't whole viriformat of exactly `games_per_chunk` games gets
  `chunk-invalid`, and one over 64 MB `chunk-too-large`: either Blocks the worker from the
  run and ends its lease. A Chunk the Batch wasn't leased gets `chunk-not-found`. Retry one
  that got no answer: a Chunk already accepted counts once.
- `POST /worker/batch/{id}/report` with a `DatagenReport`, which holds no results, keeps the
  lease alive while the engine builds and between Chunks.

A bench, a Chunk and a report get a `ReportReply`, and each extends the lease. It says
`finish` once the run has reached its target or someone finished it: finish and send the
Chunks being played, start no more, and ask for another Batch. It says `stop` once the
run is paused or cancelled, or the worker is disabled: kill the Chunks being played, and
ask for another Batch. Once the lease runs out all three get `lease-expired`, and the
Chunks not yet accepted go back to the run, to be played again from the same seeds;
sending one already accepted again gets `stop` instead. A run that ends in any way ends
its leases, but still takes the Chunks of the Batches being played then. A datagen Batch
has no PGN call: it answers `batch-not-found`. A bench, failure or report meant for the
other kind of Batch gets `report-invalid`.

**Lanes.** The CPUs that play one Batch are a Lane, and the instance decides its size: a
Batch's `lane` says which of the free CPUs it takes. A Batch of an SPSA test takes one
game's CPUs and plays one game at a time, so while CPUs are left the worker asks again at
once, and plays each Batch on its own Lane. When a Lane's Batch is done, its CPUs are free
and the worker asks again without waiting for the others. Any other Batch takes every CPU.
The worker is believed about what it plays: a lease supersedes the Batches the instance
still counted that the request doesn't name, as after a restart. A worker plays one
test at a time, so while a Lane plays, a request gets another Batch of that test or none:
none once another test should come next, or once the worker has as many Lanes on it as its
memory allows for Hash. Ask again after `retry_after`, or as soon as a Lane is done; once
every CPU is free any test may be offered. A pause, disabling the worker or a Block ends
every Batch it holds on the test, so its other Lanes' next reports get `lease-expired`.
Say hello only while no Lane plays. A request naming CPUs the latest hello didn't gets
`hello-required`.

A worker disabled on the instance gets no work until someone re-enables it there. Its
next report, bench or Batch request tells it, with a `Disabled` saying who disabled it
and why: a report or bench says `stop`, and the Batch's lease ends as for a pause, its
reported pairs kept and the rest back to the test. A `BatchOffer` holds no Batch and a
`retry_after` of about 5 minutes: keep asking at that pace.

A Batch of an SPSA test is played one Perturbation at a time, each drawn only when the
worker is about to play it. The Batch carries its first `perturbation`, which starts at
its first pair. Play its pairs with its option values, and once all of them are played,
report it with its signs and results: a report counts the pairs of whole Perturbations
only. The reply that says `continue` carries the `perturbation` to play next, the first
the Batch has left, or none once the Batch has no more. It is drawn when the report that
finishes the one before is applied, and stays the same until it is finished, so a
retried report, or one sent while it is played, gets the same one back. A report that
lists a Perturbation not yet drawn gets `report-invalid`. Once the lease runs out, the
pairs of every Perturbation not yet reported go back to the test, to be played again
with fresh signs.

Every call carries `Authorization: Bearer <worker token>` plus the `WORKER_ID_HEADER`
and `PROTOCOL_VERSION_HEADER` headers. Every reply, refused or not, carries the
instance's version in `SERVER_VERSION_HEADER`. Errors are RFC 9457 problem details whose
`type` is one of `ProblemType`. Every wait is a relative duration in seconds, never a
wall-clock time.
"""

import base64
import enum
import re
from importlib.metadata import version
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from plyforge_protocol.datagen import (
    MAX_GAMES_PER_CHUNK,
    DatagenArguments,
    DatagenCommand,
    chunk_command,
)
from plyforge_protocol.toolchain import (
    COMPANIONS,
    CPU_FLAG_MACROS,
    PROBES,
    Companion,
    Compiler,
    CpuFlag,
    OperatingSystem,
    ToolProbe,
    at_least,
    in_list_order,
    operating_system,
)
from plyforge_protocol.uci_options import RESERVED_OPTION_NAMES

if TYPE_CHECKING:
    from collections.abc import Iterable

__version__ = version("plyforge-protocol")

# Bumped for every change to the worker protocol that an older worker can't follow.
PROTOCOL_VERSION = 21

WORKER_ID_HEADER = "X-Plyforge-Worker-Id"
# On every file the instance sends, the file's own size in bytes, however it is encoded:
# a worker that has fewer bytes when the reply ends resumes rather than checking the hash.
FILE_SIZE_HEADER = "X-Plyforge-File-Size"
PROTOCOL_VERSION_HEADER = "X-Plyforge-Protocol-Version"
# On every reply to a `/worker` call, refused ones too: the instance's version, which a
# worker that updates itself relaunches as.
SERVER_VERSION_HEADER = "X-Plyforge-Server-Version"
WORKER_TOKEN_PREFIX = "plfw_"  # noqa: S105  # a public prefix, not a secret


class ProblemType(enum.StrEnum):
    """The `type` of a problem-details reply that a worker acts on."""

    UPGRADE_REQUIRED = "upgrade-required"
    TOKEN_REVOKED = "token-revoked"  # noqa: S105  # a problem type, not a secret
    HELLO_REQUIRED = "hello-required"
    BATCH_NOT_FOUND = "batch-not-found"
    LEASE_EXPIRED = "lease-expired"
    REPORT_INVALID = "report-invalid"
    BENCH_REQUIRED = "bench-required"
    BENCH_INVALID = "bench-invalid"
    FILE_NOT_FOUND = "file-not-found"
    RANGE_NOT_SATISFIABLE = "range-not-satisfiable"
    WORKER_ID_MISSING = "worker-id-missing"
    PGN_INVALID = "pgn-invalid"
    PGN_TOO_LARGE = "pgn-too-large"
    PGNS_NOT_SAVED = "pgns-not-saved"
    PGNS_DELETED = "pgns-deleted"
    PAIRS_NOT_REPORTED = "pairs-not-reported"
    CHUNK_NOT_FOUND = "chunk-not-found"
    CHUNK_INVALID = "chunk-invalid"
    CHUNK_TOO_LARGE = "chunk-too-large"


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Count = Annotated[int, Field(ge=0)]
# One side of a test: Dev, carrying the change, or Base, which it is measured against.
Side = Literal["dev", "base"]
# The largest bench a node count may be: the instance stores benches as 32-bit integers.
MAX_BENCH = 2**31 - 1
# A bench's node count.
Bench = Annotated[int, Field(ge=0, le=MAX_BENCH)]
# A file's SHA-256, in lowercase hex: how the instance and its workers name a file.
SHA256_PATTERN = r"^[0-9a-f]{64}$"
Sha256 = Annotated[str, Field(pattern=SHA256_PATTERN)]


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


# The make variables the worker sets itself.
RESERVED_MAKE_VARIABLES = frozenset({"EXE", "CC", "CXX"})


def _not_reserved(argument: str) -> str:
    """Refuse a `NAME=value` argument, or a bare `NAME`, that the worker sets itself."""
    name = argument.partition("=")[0]
    if name in RESERVED_MAKE_VARIABLES:
        raise ValueError(f"{name} is set by the worker")
    return argument


# A make variable a Build profile sets: `NAME=value`, such as `TUNE=1`.
MakeVariableAssignment = Annotated[
    str,
    Field(max_length=256, pattern=r"^[A-Za-z_][A-Za-z0-9_]*=[^\x00\r\n]*$"),
    AfterValidator(_not_reserved),
]
MAX_MAKE_VARIABLES = 16
# A make target a Build profile builds, such as `profile-build`. It can't start with
# `-`, which make would read as an option, or hold `=`, which it would read as a
# variable, nor `/` or shell metacharacters.
MakeTarget = Annotated[
    str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.+-]*$")
]
MAX_MAKE_TARGETS = 8
# The name of a `make` variable the worker doesn't set itself, such as `EVALFILE`.
MakeVariable = Annotated[
    str,
    Field(min_length=1, max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$"),
    AfterValidator(_not_reserved),
]
# The make variable a Build profile sets to the Network's path unless it says otherwise.
DEFAULT_NETWORK_MAKE_VARIABLE = "EVALFILE"

# The username git sends with a read credential. GitHub, GitLab and Gitea take a token
# as the password whatever the username.
_CREDENTIAL_USER = "x-access-token"


def credential_env(credential: str | None) -> dict[str, str]:
    """Environment that has git send `credential` to an HTTP(S) host as a basic-auth
    password. It goes in through git's environment config, so it is never written to a
    repo's config or seen on a command line."""
    if credential is None:
        return {}
    basic = base64.b64encode(f"{_CREDENTIAL_USER}:{credential}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
    }


_PAIR_RANGES = re.compile(r"^(\d+(-\d+)?(,\d+(-\d+)?)*)?$")


def parse_pair_ranges(text: str) -> list[range]:
    """The pair numbers in ranges such as `0-41,43,45`, as ascending, disjoint ranges."""
    if not _PAIR_RANGES.match(text):
        raise ValueError("must be pair numbers and ranges such as 0-41,43,45")
    ranges: list[range] = []
    for part in filter(None, text.split(",")):
        first, _, last = part.partition("-")
        pairs = range(int(first), int(last or first) + 1)
        if not pairs or (ranges and pairs.start < ranges[-1].stop):
            raise ValueError("ranges must ascend without overlapping")
        ranges.append(pairs)
    return ranges


def format_pair_ranges(pairs: Iterable[int]) -> str:
    """Pair numbers as the shortest ranges, such as `0-41,43,45`."""
    parts: list[str] = []
    numbers = sorted(set(pairs))
    start = 0
    for i, number in enumerate(numbers):
        if i + 1 < len(numbers) and numbers[i + 1] == number + 1:
            continue
        first = numbers[start]
        parts.append(str(first) if first == number else f"{first}-{number}")
        start = i + 1
    return ",".join(parts)


def _valid_pair_ranges(text: str) -> str:
    parse_pair_ranges(text)
    return text


# Pair numbers of a test as ranges, such as `0-41,43,45`.
PairRanges = Annotated[str, Field(max_length=1_000_000), AfterValidator(_valid_pair_ranges)]


# A dotted version number, such as `15` or `13.2.0`.
Version = Annotated[str, Field(max_length=32, pattern=r"^\d+(\.\d+)*$")]
ToolName = Annotated[str, Field(min_length=1, max_length=32)]
# Syzygy tables cover at most seven pieces; three is the smallest set.
MIN_SYZYGY_PIECES = 3
MAX_SYZYGY_PIECES = 7
SyzygyPieces = Annotated[int, Field(ge=MIN_SYZYGY_PIECES, le=MAX_SYZYGY_PIECES)]

# Adjudication rules for fastchess `-resign` and `-draw`.
MAX_ADJUDICATION_MOVES = 1000
MAX_ADJUDICATION_SCORE = 100_000


class ResignAdjudication(Message):
    """fastchess resignation adjudication: `-resign movecount=N score=CP twosided=true|false`."""

    move_count: Annotated[int, Field(ge=1, le=MAX_ADJUDICATION_MOVES)]
    score: Annotated[int, Field(ge=1, le=MAX_ADJUDICATION_SCORE)]
    two_sided: bool = False


class DrawAdjudication(Message):
    """fastchess draw adjudication: `-draw movenumber=N movecount=N score=CP`."""

    move_number: Annotated[int, Field(ge=1, le=MAX_ADJUDICATION_MOVES)]
    move_count: Annotated[int, Field(ge=1, le=MAX_ADJUDICATION_MOVES)]
    score: Annotated[int, Field(ge=0, le=MAX_ADJUDICATION_SCORE)]


class CoreClassUse(Message):
    """Physical cores of one speed on the worker's machine, and how many it plays on."""

    # As the probe names it, such as `P-cores`, `E-cores` or `Performance`.
    name: Annotated[str, Field(min_length=1, max_length=64)]
    cores: Annotated[int, Field(ge=1)]
    # Logical CPUs: more than `cores` with SMT.
    cpus: Annotated[int, Field(ge=1)]
    # The cores it plays on: those holding a CPU of its `cpu_list`, or where it can't
    # pin, the fastest classes' cores first, one per thread.
    in_use: Annotated[int, Field(ge=0)]
    # Its logical CPUs; None where the OS gives only counts (macOS).
    cpu_list: (
        Annotated[list[Annotated[int, Field(ge=0)]], Field(min_length=1, max_length=1024)] | None
    ) = None

    @model_validator(mode="after")
    def _consistent(self) -> CoreClassUse:
        if self.cpus < self.cores or self.in_use > self.cores:
            raise ValueError("a Core class has at least one CPU per core and uses at most all")
        return self


class CoreLayout(Message):
    """The machine's Core classes, fastest first."""

    classes: Annotated[list[CoreClassUse], Field(min_length=1, max_length=16)]
    # False when the probe fell back to one class of unknown cores, or couldn't tell
    # which CPUs are SMT siblings.
    known: bool


def _check_one_cpu_per_thread(threads: int, cpu_list: list[int] | None) -> None:
    if cpu_list is not None and not len(cpu_list) == len(set(cpu_list)) == threads:
        raise ValueError("cpu_list must name one distinct CPU for each thread")


class Capabilities(Message):
    """What the worker can do, used to decide which tests it may be given."""

    os: OperatingSystem
    arch: str
    # The CPU threads it plays games on.
    threads: Annotated[int, Field(ge=1)]
    # The CPU's model name, as the operating system gives it, if it can tell.
    cpu: Annotated[str, Field(max_length=200)] | None = None
    # The machine's logical CPUs and memory, if it can tell.
    cpus: Annotated[int, Field(ge=1)] | None = None
    ram_mb: Annotated[int, Field(ge=1)] | None = None
    # The tools the probe table found, with their versions: `git`, `make`, and
    # compilers by their `Compiler` name.
    tools: Annotated[dict[ToolName, Version], Field(max_length=32)] = Field(default_factory=dict)
    # The CPU flags each compiler's `native` builds may use: an older compiler may not
    # know a flag the CPU has.
    cpu_flags: dict[Compiler, list[CpuFlag]] = Field(default_factory=dict)
    # The most pieces its Syzygy tables cover; None without tables.
    syzygy: SyzygyPieces | None = None
    # The logical CPUs it plays on, one per thread, where it pins its games and benches:
    # game slot i, and its bench, run on the i-th. None where it can't pin (macOS).
    cpu_list: (
        Annotated[list[Annotated[int, Field(ge=0)]], Field(min_length=1, max_length=1024)] | None
    ) = None
    # Its Core classes; None from a worker too old to send them.
    topology: CoreLayout | None = None

    @model_validator(mode="after")
    def _one_cpu_per_thread(self) -> Capabilities:
        _check_one_cpu_per_thread(self.threads, self.cpu_list)
        return self

    @property
    def all_cpus(self) -> CpuSet:
        """Every CPU thread it plays on."""
        return CpuSet(threads=self.threads, cpu_list=self.cpu_list)


class CpuSet(Message):
    """Some of the CPU threads a worker plays on: which CPUs they are, or only how many
    where the worker can't pin (macOS)."""

    threads: Annotated[int, Field(ge=1)]
    # One logical CPU per thread, in the order of the worker's `Capabilities.cpu_list`.
    cpu_list: (
        Annotated[list[Annotated[int, Field(ge=0)]], Field(min_length=1, max_length=1024)] | None
    ) = None

    @model_validator(mode="after")
    def _one_cpu_per_thread(self) -> CpuSet:
        _check_one_cpu_per_thread(self.threads, self.cpu_list)
        return self

    def first(self, threads: int) -> CpuSet:
        """The first `threads` of them."""
        cpus = None if self.cpu_list is None else self.cpu_list[:threads]
        return CpuSet(threads=threads, cpu_list=cpus)


class AcceptedCompiler(Message):
    """A compiler a Build profile builds with, if it is at least `min_version`."""

    compiler: Compiler
    min_version: Version | None = None

    def __str__(self) -> str:
        """Such as `clang 15 or newer`, or `gcc` with no minimum."""
        if self.min_version is None:
            return self.compiler.value
        return f"{self.compiler.value} {self.min_version} or newer"


class UsedCompiler(Message):
    """The compiler a worker built an engine with."""

    compiler: Compiler
    version: Version

    def __str__(self) -> str:
        """Such as `gcc 15.2.0`."""
        return f"{self.compiler.value} {self.version}"


def choose_compiler(
    accepted: Iterable[AcceptedCompiler],
    capabilities: Capabilities,
    cpu_flags: Iterable[CpuFlag] = (),
) -> UsedCompiler | None:
    """The first accepted compiler the worker has, new enough and seeing every one of
    `cpu_flags`; None if there is none."""
    needed = set(cpu_flags)
    for wanted in accepted:
        version = capabilities.tools.get(wanted.compiler)
        if (
            version is not None
            and (wanted.min_version is None or at_least(version, wanted.min_version))
            and needed <= set(capabilities.cpu_flags.get(wanted.compiler, ()))
        ):
            return UsedCompiler(compiler=wanted.compiler, version=version)
    return None


class Hello(Message):
    """Sent at startup and whenever the Capabilities change. A hello is a restart."""

    name: Annotated[str, Field(min_length=1, max_length=100)]
    version: str
    capabilities: Capabilities


class Welcome(Message):
    server_version: str
    protocol_version: int
    # How long to wait before asking again when there's no work.
    retry_after: float


class NetworkSpec(Message):
    """The Network one side builds with: one of the Batch's `files`, and the make
    variable its Build profile sets to the Network's path."""

    sha256: Sha256
    make_variable: MakeVariable


class BuildSpec(Message):
    """How to build one side of a test, or a Datagen run's engine."""

    engine: str
    # The Engine's repo, or the fork of the test's or run's author that the commit came from.
    repo_url: str
    # The Revision as its author typed it, and the commit it was pinned to.
    ref: str
    sha: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    build_dir: BuildDir
    # The make targets its Build profile builds, in order; empty builds make's default.
    make_targets: Annotated[list[MakeTarget], Field(max_length=MAX_MAKE_TARGETS)] = Field(
        default_factory=list
    )
    # The `NAME=value` make variables its Build profile sets.
    make_variables: Annotated[
        list[MakeVariableAssignment], Field(max_length=MAX_MAKE_VARIABLES)
    ] = Field(default_factory=list)
    # The read credential of a private repo, sent as a basic-auth password over HTTP(S).
    credential: str | None = None
    # The compilers its Build profile accepts, in order of preference, and the CPU flags
    # it requires: the worker builds with the first it has that sees those flags,
    # passing gcc and clang to make as `CC=` and `CXX=`.
    compilers: Annotated[list[AcceptedCompiler], Field(min_length=1)]
    cpu_flags: list[CpuFlag] = Field(default_factory=list)
    # The Network this side builds with: the worker sets its make variable to the
    # Network's absolute path in the file cache, after `make_variables`, so its value wins.
    # None when the side has no Network or its Build profile sets no variable.
    network: NetworkSpec | None = None


class BookFormat(enum.StrEnum):
    """How fastchess reads a Book: one position per line, or one game per opening."""

    EPD = "epd"
    PGN = "pgn"


class BookVariant(enum.StrEnum):
    """The chess a Book's openings are for: FRC Books are played as Fischer Random."""

    STANDARD = "standard"
    FRC = "frc"


class BookSpec(Message):
    """The Book a test's games open from: one of the Batch's `files`, and how
    fastchess plays it."""

    sha256: Sha256
    format: BookFormat
    variant: BookVariant
    # PGN only: how many plies of each game to play; None plays every move given.
    plies: Annotated[int, Field(ge=1)] | None = None


class BatchRequest(Message):
    """Asks for a Batch to play on the worker's free CPUs: all those no Lane plays on."""

    free: CpuSet
    # The IDs of the Batches its Lanes play on the other CPUs. A new lease supersedes the
    # rest of the worker's Batches: it never got them, or it left them.
    playing: Annotated[list[int], Field(max_length=1024)]


class Batch(Message):
    """A contiguous run of game pairs from one test, leased to one Lane of a worker.

    A pair's number fixes its opening: pair n plays position n of the test's `book`
    shuffled with `opening_seed`, wrapping round when the Book runs out, and both games
    of the pair start from it with colours swapped. fastchess does this given
    `-openings ... order=random start=<pair_start + 1>` and `-srand <opening_seed>`. A
    Batch reissued after an expired lease keeps its pair numbers, and so its openings.
    Without a Book, games start from the initial position.
    """

    kind: Literal["test"] = "test"
    id: int
    test_id: int
    pair_start: Count
    pair_count: Annotated[int, Field(ge=1)]
    opening_seed: Count
    # The CPUs the Batch plays and benches on, out of the request's free ones.
    lane: CpuSet
    # Games played at once: one for an SPSA test, otherwise the worker's threads over the
    # most threads a side's engine uses per game, or fewer if its memory for Hash is short.
    concurrency: Annotated[int, Field(ge=1)]
    # Each side's engine's `Threads` UCI option.
    dev_threads: Annotated[int, Field(ge=1)]
    base_threads: Annotated[int, Field(ge=1)]
    dev_hash: Annotated[int, Field(ge=1)] | None = None
    base_hash: Annotated[int, Field(ge=1)] | None = None
    dev_options: str = ""
    base_options: str = ""
    # The Syzygy tables fastchess adjudicates with, by pieces; None for no tables.
    syzygy: SyzygyPieces | None = None
    # Resignation and evaluation-based draw adjudication; None when disabled.
    resign: ResignAdjudication | None = None
    draw: DrawAdjudication | None = None
    # The test's time control at Reference NPS: a fastchess clock such as `10+0.1`, or
    # `MT=<ms>`, `N=<nodes>` or `D=<depth>` (`plyforge_protocol.time_control`).
    tc: str
    dev: BuildSpec
    base: BuildSpec
    lease_seconds: float
    # The files the test plays with, such as its Book and each side's Network, by
    # SHA-256: fetch them from `GET /worker/files/{sha256}` before building.
    files: Annotated[list[Sha256], Field(max_length=16)] = Field(default_factory=list)
    book: BookSpec | None = None
    # An SPSA test's first Perturbation to play, from the Batch's first pair; the reply to
    # the report that finishes it carries the next. None for other tests.
    perturbation: Perturbation | None = None
    # Whether the test saves PGNs: if so, upload the games of the pairs reported
    # finished once the final report is in, with `PUT /worker/batch/{id}/pgn`.
    save_pgns: bool = False

    @model_validator(mode="after")
    def _book_is_one_of_the_files(self) -> Batch:
        if self.book is not None and self.book.sha256 not in self.files:
            raise ValueError("book must be one of the Batch's files")
        return self

    @model_validator(mode="after")
    def _networks_are_among_the_files(self) -> Batch:
        for spec in (self.dev, self.base):
            if spec.network is not None and spec.network.sha256 not in self.files:
                raise ValueError("each side's network must be one of the Batch's files")
        return self

    @model_validator(mode="after")
    def _perturbation_starts_the_batch(self) -> Batch:
        first = self.perturbation
        if first is not None and (
            first.pair_start != self.pair_start or first.pair_count > self.pair_count
        ):
            raise ValueError("perturbation must cover the Batch's first pairs")
        return self


# Which way a Perturbation nudges a parameter for Dev.
Sign = Literal[1, -1]
# An engine option's name, as its UCI `setoption name` takes it.
OptionName = Annotated[str, Field(min_length=1, max_length=100)]
# An SPSA parameter's value: whole for an integer parameter.
OptionValue = int | float


class PerturbedParameter(Message):
    """One tuned parameter of a Perturbation: which way it is nudged for Dev, and the
    value each side's engine is given for it."""

    name: OptionName
    sign: Sign
    dev: OptionValue
    base: OptionValue


class Perturbation(Message):
    """A contiguous run of an SPSA Batch's pairs played with one set of signs, giving
    each side's engine its value of every tuned parameter. A pair keeps its opening,
    as in any Batch."""

    id: int
    pair_start: Count
    pair_count: Annotated[int, Field(ge=1)]
    parameters: Annotated[list[PerturbedParameter], Field(min_length=1)]

    @model_validator(mode="after")
    def _one_entry_per_parameter(self) -> Perturbation:
        names = [parameter.name for parameter in self.parameters]
        if len(set(names)) != len(names):
            raise ValueError("each parameter must appear once")
        return self


# A Chunk's seed: an unsigned 64-bit number.
Seed = Annotated[int, Field(ge=0, lt=2**64)]


class LeasedChunk(Message):
    """A Chunk to play: its number in its Datagen run, and the seed its games follow from."""

    index: Count
    seed: Seed


class DatagenBatch(Message):
    """Chunks of one Datagen run, leased to a worker to play one per thread of its Lane at a
    time. Batches of both kinds share their IDs, so an ID names one Batch."""

    kind: Literal["datagen"] = "datagen"
    id: int
    run_id: int
    # Every CPU the worker has.
    lane: CpuSet
    build: BuildSpec
    # The Engine's command template, and what fills its `{extra}`.
    command: DatagenCommand
    extra_args: DatagenArguments
    games_per_chunk: Annotated[int, Field(ge=1, le=MAX_GAMES_PER_CHUNK)]
    chunks: Annotated[list[LeasedChunk], Field(min_length=1)]
    lease_seconds: float
    # The files it builds with, its Network's if it has one, by SHA-256: fetch them from
    # `GET /worker/files/{sha256}` before building.
    files: Annotated[list[Sha256], Field(max_length=16)] = Field(default_factory=list)

    @model_validator(mode="after")
    def _network_is_among_the_files(self) -> DatagenBatch:
        network = self.build.network
        if network is not None and network.sha256 not in self.files:
            raise ValueError("the build's network must be one of the Batch's files")
        return self


class Disabled(Message):
    """Why the worker gets no work: it is disabled on the instance, by `by` (a username),
    until someone re-enables it there."""

    by: str
    reason: str


class BatchOffer(Message):
    """A Batch to play, or how long to wait before asking again; with `disabled` when the
    worker is disabled, which gets no Batch."""

    batch: Annotated[Batch | DatagenBatch, Field(discriminator="kind")] | None = None
    retry_after: float | None = None
    disabled: Disabled | None = None


class BenchResult(Message):
    """One engine's `<binary> bench`, run on every game slot of the Batch at once: each
    slot's node count and nodes per second, in slot order."""

    nodes: Annotated[list[Bench], Field(min_length=1, max_length=1024)]
    nps: Annotated[list[Annotated[float, Field(gt=0)]], Field(min_length=1, max_length=1024)]

    @model_validator(mode="after")
    def _one_result_per_slot(self) -> BenchResult:
        if len(self.nodes) != len(self.nps):
            raise ValueError("nodes and nps must hold one value for each slot")
        return self


class Compiled(Message):
    """The compilers the worker built, or tried to build, each side with; None for a
    side it hadn't got to, or had no accepted compiler for."""

    dev_compiler: UsedCompiler | None = None
    base_compiler: UsedCompiler | None = None


class BenchReport(Compiled):
    """Both engines' benches, run after a short warm-up at the start of a Batch."""

    dev: BenchResult
    base: BenchResult


class BenchFailure(Compiled):
    """One engine's bench crashed, timed out or printed no node count and speed. The
    worker is Blocked from the test, like one whose bench doesn't match."""

    failed: Side
    # What went wrong, such as `stub-1a2b3c bench exited with 1`.
    error: Annotated[str, Field(min_length=1, max_length=500)]


# The most of a build log a worker sends: its last 64 KB.
LOG_TAIL_BYTES = 64 * 1024


def log_tail(output: bytes) -> str:
    """The end of a command's output, as text of at most LOG_TAIL_BYTES in UTF-8.

    Bytes that aren't UTF-8, and NULs, which the instance can't store, become
    replacement characters. A character the cut splits is dropped."""
    text = output[-LOG_TAIL_BYTES:].decode(errors="replace").replace("\x00", "\ufffd")
    return text.encode()[-LOG_TAIL_BYTES:].decode(errors="ignore")


def _fits_the_log_tail(text: str) -> str:
    if len(text.encode()) > LOG_TAIL_BYTES:
        raise ValueError(f"must be at most {LOG_TAIL_BYTES} bytes in UTF-8")
    return text


def _no_nul(text: str) -> str:
    if "\x00" in text:
        raise ValueError("must not contain a NUL character")
    return text


class BuildFailure(Compiled):
    """Building one engine failed: cloning, checking out or compiling it. The worker is
    Blocked from the test, and doesn't try the build again on its own."""

    failed: Side
    # What went wrong, such as `make -j exited with 2`.
    error: Annotated[str, Field(min_length=1, max_length=500), AfterValidator(_no_nul)]
    # The end of the build's output, as `log_tail` cuts it.
    log: Annotated[
        str,
        Field(max_length=LOG_TAIL_BYTES),
        AfterValidator(_fits_the_log_tail),
        AfterValidator(_no_nul),
    ]


class FileFailure(Message):
    """A file the Batch needs had a SHA-256 that didn't match, or the instance didn't
    hold it, after one retry. The worker is Blocked from the test, and keeps no copy of
    the file. A transfer that breaks off is retried, never sent as a failure."""

    file: Sha256
    # What went wrong, such as `SHA-256 mismatch: got 1a2b3c...`.
    error: Annotated[str, Field(min_length=1, max_length=500), AfterValidator(_no_nul)]


class DatagenBench(Message):
    """The bench of a Datagen run's engine, on every thread of the Batch's Lane at once."""

    bench: BenchResult


# Where a Datagen run's engine failed.
DatagenStage = Literal["build", "bench", "datagen"]


class DatagenFailure(Message):
    """A Datagen run's engine failed: it didn't build, its bench failed, or its datagen
    exited with another status than 0 or wrote no file. The worker is Blocked from the run,
    and doesn't try again on its own."""

    failed: DatagenStage
    # What went wrong, such as `the datagen of Chunk 7 exited with 1`.
    error: Annotated[str, Field(min_length=1, max_length=500), AfterValidator(_no_nul)]
    # The end of what the build or the engine printed, as `log_tail` cuts it.
    log: Annotated[
        str,
        Field(max_length=LOG_TAIL_BYTES),
        AfterValidator(_fits_the_log_tail),
        AfterValidator(_no_nul),
    ]


# What `POST /worker/batch/{id}/failure` takes: each Blocks the worker from the Batch's test
# or Datagen run.
Failure = BuildFailure | FileFailure | DatagenFailure


class PlayBatch(Message):
    """Play the Batch at `tc`: the test's time control scaled by `nps_factor`. A clock's
    base time and increment and a movetime (`MT=<ms>`, to the whole millisecond) are
    scaled; nodes (`N=<nodes>`) and depth (`D=<depth>`) never are."""

    action: Literal["play"] = "play"
    tc: str
    # The test's Reference NPS over the worker's measured speed.
    nps_factor: float
    lease_seconds: float


class StopBatch(Message):
    """Don't play the Batch: the worker is Blocked from the test or disabled, or the test
    has finished, and the Batch's pairs went back to it. Ask for another Batch next."""

    action: Literal["stop"] = "stop"
    # None when the bench failed and so measured no speed.
    nps_factor: float | None = None
    # Set when the worker is disabled.
    disabled: Disabled | None = None


# The reply to a bench.
BenchReply = Annotated[PlayBatch | StopBatch, Field(discriminator="action")]


class Termination(enum.StrEnum):
    """How a game ended: fastchess's `termination` enum."""

    NORMAL = "normal"
    ADJUDICATION = "adjudication"
    TIME_FORFEIT = "time_forfeit"
    ILLEGAL_MOVE = "illegal_move"
    DISCONNECT = "disconnect"
    STALL = "stall"
    INTERRUPTED = "interrupted"


Pentanomial = Annotated[list[Count], Field(min_length=5, max_length=5)]


class PairResults(Message):
    """A run of finished game pairs, from Dev's point of view: the pairs by Dev's points
    in the pair, and Dev's games in them.

    A message that carries results extends this, so its fields stay flat in the JSON;
    `results` gives them alone, for adding and comparing.
    """

    # Finished pairs by Dev's points in the pair: [0, 0.5, 1, 1.5, 2], so LL, LD,
    # WL+DD, WD and WW.
    pentanomial: Pentanomial
    wins: Count
    losses: Count
    draws: Count

    @staticmethod
    def empty() -> PairResults:
        """No pairs at all: what adding up no results gives."""
        return PairResults(pentanomial=[0] * 5, wins=0, losses=0, draws=0)

    @property
    def results(self) -> PairResults:
        """These results alone, without whatever else the message carries."""
        return PairResults(
            pentanomial=list(self.pentanomial),
            wins=self.wins,
            losses=self.losses,
            draws=self.draws,
        )

    @property
    def pairs(self) -> int:
        return sum(self.pentanomial)

    @property
    def games(self) -> int:
        return self.wins + self.losses + self.draws

    def _counts(self) -> list[int]:
        return [*self.pentanomial, self.wins, self.losses, self.draws]

    def counts_agree(self) -> bool:
        """Whether Dev's game counts could come from these pairs: LL, LD, WL+DD, WD and
        WW leave at least so many wins, losses and draws, and the same points."""
        ll, ld, middle, wd, ww = self.pentanomial
        return (
            self.games == 2 * self.pairs
            and self.wins >= 2 * ww + wd
            and self.losses >= 2 * ll + ld
            and self.draws >= ld + wd
            and 2 * self.wins + self.draws == ld + 2 * middle + 3 * wd + 4 * ww
        )

    def covers(self, earlier: PairResults) -> bool:
        """Whether these results could follow from `earlier` as more pairs finish: no
        pentanomial bucket, wins, losses or draws counts fewer."""
        return all(
            mine >= theirs for mine, theirs in zip(self._counts(), earlier._counts(), strict=True)
        )

    def __add__(self, other: PairResults) -> PairResults:
        """These results and `other`'s, of disjoint pairs, counted together."""
        return PairResults(
            pentanomial=[a + b for a, b in zip(self.pentanomial, other.pentanomial, strict=True)],
            wins=self.wins + other.wins,
            losses=self.losses + other.losses,
            draws=self.draws + other.draws,
        )


class PerturbationResult(PairResults):
    """A Perturbation whose pairs were all played, from Dev's point of view, with the
    signs it was drawn with."""

    id: int
    # Each parameter's sign, by name, as the Perturbation was drawn.
    signs: Annotated[dict[OptionName, Sign], Field(min_length=1)]


class Report(PairResults):
    """Cumulative totals for a Batch's finished pairs, from Dev's point of view.

    Only pairs with both games played count, in every field. The instance replaces the
    Batch's previous report, so sending it twice counts once. In an SPSA Batch, the
    finished pairs are exactly those of the Perturbations listed, each played whole,
    and the totals are theirs.
    """

    # The finished pairs' numbers, all inside the Batch.
    finished: PairRanges = ""
    endings: dict[Termination, Count] = Field(default_factory=dict)
    # Every Perturbation of the Batch played whole so far, in an SPSA Batch.
    perturbations: list[PerturbationResult] = Field(default_factory=list)


class DatagenReport(Message):
    """A report on a datagen Batch, which only keeps its lease alive: its Chunks count when
    they are uploaded."""


# What the worker does next. `finish` is only for a datagen Batch: finish the Chunks being
# played, and start no more.
ReportAction = Literal["continue", "finish", "stop"]


class ReportReply(Message):
    """The reply to a report, and to a Chunk's upload and a datagen Batch's bench."""

    action: ReportAction
    lease_seconds: float
    # Set, with `stop`, when the worker is disabled.
    disabled: Disabled | None = None
    # With `continue`, the Perturbation of an SPSA Batch to play now or next: the first
    # not yet reported finished. None when the Batch has no more, and for other tests.
    perturbation: Perturbation | None = None


__all__ = [
    "COMPANIONS",
    "CPU_FLAG_MACROS",
    "DEFAULT_NETWORK_MAKE_VARIABLE",
    "FILE_SIZE_HEADER",
    "LOG_TAIL_BYTES",
    "MAX_ADJUDICATION_MOVES",
    "MAX_ADJUDICATION_SCORE",
    "MAX_BENCH",
    "MAX_GAMES_PER_CHUNK",
    "MAX_MAKE_TARGETS",
    "MAX_MAKE_VARIABLES",
    "MAX_SYZYGY_PIECES",
    "MIN_SYZYGY_PIECES",
    "PROBES",
    "PROTOCOL_VERSION",
    "PROTOCOL_VERSION_HEADER",
    "RESERVED_MAKE_VARIABLES",
    "RESERVED_OPTION_NAMES",
    "SERVER_VERSION_HEADER",
    "SHA256_PATTERN",
    "WORKER_ID_HEADER",
    "WORKER_TOKEN_PREFIX",
    "AcceptedCompiler",
    "Batch",
    "BatchOffer",
    "BatchRequest",
    "BenchFailure",
    "BenchReply",
    "BenchReport",
    "BenchResult",
    "BookFormat",
    "BookSpec",
    "BookVariant",
    "BuildDir",
    "BuildFailure",
    "BuildSpec",
    "Capabilities",
    "Companion",
    "Compiled",
    "Compiler",
    "CoreClassUse",
    "CoreLayout",
    "CpuFlag",
    "CpuSet",
    "DatagenArguments",
    "DatagenBatch",
    "DatagenBench",
    "DatagenCommand",
    "DatagenFailure",
    "DatagenReport",
    "DatagenStage",
    "Disabled",
    "DrawAdjudication",
    "Failure",
    "FileFailure",
    "Hello",
    "LeasedChunk",
    "MakeTarget",
    "MakeVariable",
    "MakeVariableAssignment",
    "NetworkSpec",
    "OperatingSystem",
    "OptionName",
    "OptionValue",
    "PairRanges",
    "PairResults",
    "Pentanomial",
    "Perturbation",
    "PerturbationResult",
    "PerturbedParameter",
    "PlayBatch",
    "ProblemType",
    "Report",
    "ReportAction",
    "ReportReply",
    "ResignAdjudication",
    "Sha256",
    "Side",
    "Sign",
    "StopBatch",
    "SyzygyPieces",
    "Termination",
    "ToolProbe",
    "UsedCompiler",
    "Version",
    "Welcome",
    "at_least",
    "choose_compiler",
    "chunk_command",
    "credential_env",
    "format_pair_ranges",
    "in_list_order",
    "log_tail",
    "operating_system",
    "parse_pair_ranges",
]
