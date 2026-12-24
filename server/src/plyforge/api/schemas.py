"""Pydantic models of the HTTP API. They are the source of the generated TS client."""

import enum
import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from fastapi import Query
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    JsonValue,
    PositiveInt,
    StringConstraints,
    model_validator,
    with_config,
)

from plyforge.api.redaction import public_worker_name, short_commit_ref
from plyforge.book_lifecycle import DefaultKind
from plyforge.defaults import (
    DEFAULT_PRIORITY,
    DEFAULT_THROUGHPUT,
    ClonedPath,
    DraftOverrides,
    Hash,
    InstanceDefaults,
    PresetSettings,
    Priority,
    ProfileName,
    SettingPath,
    Sha256,
    SidedSettings,
    Source,
    SpsaParameter,
    Threads,
    Throughput,
)
from plyforge.eligibility import Requirement
from plyforge.models import (
    TITLE_LENGTH,
    AuditAction,
    AuditSubject,
    BlockReason,
    BookFormat,
    BookState,
    BookVariant,
    DatagenAction,
    DatagenBlockReason,
    DatagenPauseReason,
    DeliveryState,
    DisableLevel,
    NetworkState,
    Role,
    ScaleMethod,
    Side,
    TestAction,
    TestState,
    TestType,
    TokenScope,
    UserStatus,
    Verdict,
    WebhookEventType,
    WebhookFormat,
)
from plyforge.problems import ValidationProblemDetail
from plyforge.stats import EloModel
from plyforge_protocol import (
    DEFAULT_NETWORK_MAKE_VARIABLE,
    MAX_BENCH,
    MAX_GAMES_PER_CHUNK,
    MAX_MAKE_TARGETS,
    MAX_MAKE_VARIABLES,
    AcceptedCompiler,
    BuildDir,
    Compiler,
    CpuFlag,
    DatagenArguments,
    DatagenCommand,
    DrawAdjudication,
    MakeTarget,
    MakeVariable,
    MakeVariableAssignment,
    OperatingSystem,
    ResignAdjudication,
    SyzygyPieces,
)

Username = Annotated[
    str, Field(min_length=1, max_length=39, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
]
NewPassword = Annotated[str, Field(min_length=8, max_length=1024)]


# The highest cap an admin may set on a Book's size: 64 GB.
MAX_BOOK_MB = 65536
# The highest cap an admin may set on a Network's size: 64 GB.
MAX_NETWORK_MB = 65536


class Model(BaseModel):
    model_config = ConfigDict(
        from_attributes=True, json_schema_serialization_defaults_required=True
    )


# For a model holding a sparse layer of test settings, a TypedDict whose keys may be
# absent. Pydantic applies the enclosing model's `json_schema_serialization_defaults_
# required` to a TypedDict's keys, marking them all required in responses. The model
# must have no defaults of its own, which this would leave optional.
LAYER_HOLDER_CONFIG = ConfigDict(
    from_attributes=True, json_schema_serialization_defaults_required=False
)


class User(Model):
    username: str
    role: Role
    # A pending account awaits an admin's approval and may do nothing else.
    status: UserStatus
    # Whether an admin granted it the datagen permission, to create Datagen runs,
    # resume them and raise their targets. Approvers and admins may without it.
    datagen_permission: bool


class Page[T](Model):
    """One page of a list. `total` counts every item that matches the filters."""

    items: list[T]
    total: int
    limit: int
    offset: int


class UserPage(Page[User]):
    pass


class Paging(BaseModel):
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


PagingQuery = Annotated[Paging, Query()]


class UserFilters(Paging):
    """One page of accounts, by username, keeping those in any of `status`. Only admins
    see pending accounts."""

    status: list[UserStatus] = []


UserFiltersQuery = Annotated[UserFilters, Query()]


class UserUpdate(Model):
    """An admin's change to an account. Approving a pending account makes it active,
    with `role` if given. Deactivating one signs it out everywhere and revokes its
    worker and API tokens; its running tests carry on."""

    model_config = ConfigDict(extra="forbid")

    role: Role | None = None
    status: Literal[UserStatus.ACTIVE, UserStatus.DEACTIVATED] | None = None
    datagen_permission: bool | None = None


class NewPasswordReset(Model):
    """A one-time link that sets a new password for the account. Pass it on: the
    instance sends no email. It is in this reply only."""

    link: str
    expires_at: datetime


class PasswordResetRequest(Model):
    token: str
    password: NewPassword


class PasswordChange(Model):
    current_password: str
    new_password: NewPassword


class InviteCreate(Model):
    role: Role = Role.MEMBER
    # Grants whoever joins by it the datagen permission.
    datagen_permission: bool = False
    expires_in_days: Annotated[int, Field(ge=1, le=365)] = 7


class Invite(Model):
    """An Invite nobody has used yet. It may have expired."""

    id: int
    role: Role
    datagen_permission: bool
    created_by: str
    created_at: datetime
    expires_at: datetime


class InvitePage(Page[Invite]):
    pass


class NewInvite(Invite):
    """An Invite just created. `link` is shown this once and never again."""

    link: str


class InvitePreview(Model):
    """What an Invite's link offers, before someone joins with it."""

    role: Role
    expires_at: datetime


class Registration(Model):
    """How people may join and sign in: whether they may register without an Invite,
    and wait for approval, and whether they may use GitHub as well as a password."""

    open: bool
    github: bool


class RegisterRequest(Model):
    """Join with an Invite's token, which skips approval, or without one when
    registration is open, to wait for an admin's approval. The account signs in with
    the password given or, with `github`, with the GitHub account this browser just
    signed in with."""

    username: Username
    password: NewPassword | None = None
    github: bool = False
    invite: str | None = None

    @model_validator(mode="after")
    def _one_sign_in_method(self) -> RegisterRequest:
        if (self.password is None) == (not self.github):
            raise ValueError("give a password, or set github to join with GitHub")
        return self


class GitHubIdentity(Model):
    """The GitHub account this browser signed in with, which no account links yet."""

    login: str


class GitHubAuthorization(Model):
    """GitHub's page to send the browser to, to finish what was started."""

    url: str


class SignInMethods(Model):
    """How the signed-in account signs in. It always keeps at least one way."""

    password: bool
    # The linked GitHub account's login, as of its last sign-in.
    github: str | None


class PublicViewAvailability(Model):
    open_registration: bool


class InstanceSettings(Model):
    public_view: bool
    allow_search_engines: bool
    # People may register without an Invite and wait for an admin's approval.
    open_registration: bool
    # People may join and sign in with GitHub, through the OAuth app below.
    github_sign_in: bool
    github_client_id: str | None
    # The secret is write-only.
    github_client_secret_set: bool
    # The callback URL to give the OAuth app at GitHub, at the instance's public URL.
    github_callback_url: str
    # The largest a Book's plain text may be, in MB (MiB).
    max_book_mb: int
    # The largest a Network may be, in MB (MiB), as it was uploaded.
    max_network_mb: int
    # PGN retention, each off when None: delete a closed test's PGNs this many days
    # after it finished, and keep all PGNs within this many MB (MiB) by deleting the
    # oldest closed tests' first. A running test's PGNs are never deleted.
    pgn_retention_days: int | None
    pgn_max_mb: int | None
    # Training data retention, each off when None: the same for ended Datagen runs' Training
    # data. A run that is still going never loses any.
    training_data_retention_days: int | None
    training_data_max_mb: int | None
    # Once all Training data takes this many MB (MiB), queued and running Datagen runs are
    # paused, and none is resumed. It starts at half the disk's free space.
    training_data_cap_mb: int


class InstanceSettingsUpdate(Model):
    model_config = ConfigDict(extra="forbid")

    public_view: bool | None = None
    allow_search_engines: bool | None = None
    open_registration: bool | None = None
    # Turning GitHub sign-in on needs the OAuth app's client ID and secret.
    github_sign_in: bool | None = None
    github_client_id: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    github_client_secret: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    max_book_mb: Annotated[int, Field(ge=1, le=MAX_BOOK_MB)] | None = None
    max_network_mb: Annotated[int, Field(ge=1, le=MAX_NETWORK_MB)] | None = None
    # Null switches that retention rule off; leaving it out keeps it as it is.
    pgn_retention_days: Annotated[int, Field(ge=1, le=36_500)] | None = None
    pgn_max_mb: Annotated[int, Field(ge=1, le=1 << 30)] | None = None
    training_data_retention_days: Annotated[int, Field(ge=1, le=36_500)] | None = None
    training_data_max_mb: Annotated[int, Field(ge=1, le=1 << 30)] | None = None
    # The cap has no off: null keeps it as it is.
    training_data_cap_mb: Annotated[int, Field(ge=1, le=1 << 30)] | None = None


class VerdictFilter(enum.StrEnum):
    """A finished test's Verdict, or `none` for one that ended without one."""

    PASSED = "passed"
    FAILED = "failed"
    NONE = "none"


class TestFilters(Paging):
    """One page of tests, newest first, keeping only those that match every filter given."""

    # Any of these states.
    state: list[TestState] = []
    # Any of these types.
    type: list[TestType] = []
    # The Engine's slug.
    engine: str | None = None
    # The author's username, in any case.
    author: str | None = None
    # Finished tests with this Verdict, or with none.
    verdict: VerdictFilter | None = None


TestFiltersQuery = Annotated[TestFilters, Query()]


class SetupRequest(Model):
    token: str
    username: Username
    password: NewPassword


class SignInRequest(Model):
    username: str
    password: str


# A branch, tag or commit hash, as typed. Never an option to git.
Ref = Annotated[str, Field(min_length=1, max_length=255, pattern=r"^[^\s-]\S*$")]
# A bench's node count, which a commit's `Bench:` line gives.
Bench = Annotated[int, Field(ge=0, le=MAX_BENCH)]
PresetName = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^\S(.*\S)?$")]
TestTitle = Annotated[str, StringConstraints(strip_whitespace=True, max_length=TITLE_LENGTH)]
TestDescription = Annotated[str, StringConstraints(strip_whitespace=True, max_length=10_000)]

# Nodes per second, as a bench reports them.
Nps = Annotated[int, Field(ge=1, le=2**31 - 1)]

EngineName = Annotated[str, Field(min_length=1, max_length=64, pattern=r"[A-Za-z0-9]")]
Slug = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
RepoUrl = Annotated[str, Field(min_length=1, max_length=2048)]
MakeTargets = Annotated[list[MakeTarget], Field(max_length=MAX_MAKE_TARGETS)]
MakeVariables = Annotated[list[MakeVariableAssignment], Field(max_length=MAX_MAKE_VARIABLES)]
Compilers = Annotated[list[AcceptedCompiler], Field(min_length=1, max_length=8)]
# A read credential: a token git sends as a basic-auth password.
Credential = Annotated[str, Field(min_length=1, max_length=1024, pattern=r"^\S+$")]


def _each_compiler_once(compilers: list[AcceptedCompiler] | None) -> None:
    if compilers is not None and len({c.compiler for c in compilers}) != len(compilers):
        raise ValueError("Name each compiler once.")


def _gcc_then_clang() -> list[AcceptedCompiler]:
    return [AcceptedCompiler(compiler=Compiler.GCC), AcceptedCompiler(compiler=Compiler.CLANG)]


class BuildProfile(Model):
    name: str
    build_dir: str
    # The make targets it builds, in order; empty builds make's default target.
    make_targets: list[str]
    # The `NAME=value` make variables it sets.
    make_variables: list[str]
    # The `make` variable a worker sets to the Network's path, such as `EVALFILE`; null
    # for an engine that bundles or downloads its own network.
    network_make_variable: str | None
    is_default: bool
    # None uses the Engine's.
    reference_nps: int | None
    # Whether a test needs each side's bench up front, typed or from the commit's
    # `Bench:` line; off, the first bench a worker reports becomes the expected one.
    check_bench: bool
    # The compilers it builds with, in order of preference; a worker uses the first it
    # has.
    compilers: list[AcceptedCompiler]
    # CPU flags a worker must have.
    cpu_flags: list[CpuFlag]
    # The operating systems a worker may run; empty allows any.
    oses: list[OperatingSystem]


class BuildSettings(Model):
    """How a Build profile builds and what it needs of a worker: where it runs `make`,
    relative to the repository root, which make targets it builds (empty builds make's
    default), with which make variables, the `make` variable a
    worker sets to the Network's path (null for an engine that bundles or downloads its
    own), whether it checks each side's bench against its commit, its compilers in order
    of preference, its required CPU flags and the operating systems it allows (empty
    allows any)."""

    build_dir: BuildDir = "."
    make_targets: MakeTargets = []
    make_variables: MakeVariables = []
    network_make_variable: MakeVariable | None = DEFAULT_NETWORK_MAKE_VARIABLE
    check_bench: bool = True
    compilers: Compilers = Field(default_factory=_gcc_then_clang)
    cpu_flags: list[CpuFlag] = []
    oses: list[OperatingSystem] = []

    @model_validator(mode="after")
    def _compilers_once(self) -> Self:
        _each_compiler_once(self.compilers)
        return self


class BuildProfileCreate(BuildSettings):
    name: ProfileName
    # Makes it the Engine's default profile in place of the current one.
    is_default: bool = False
    # None uses the Engine's.
    reference_nps: Nps | None = None


class BuildProfileUpdate(Model):
    """The settings to change; those left out stay. `reference_nps` null falls back to the
    Engine's, and `network_make_variable` null means the engine needs no Network path.
    `is_default` true makes it the default; to move the default, make another
    profile the default."""

    model_config = ConfigDict(extra="forbid")

    name: ProfileName | None = None
    build_dir: BuildDir | None = None
    make_targets: MakeTargets | None = None
    make_variables: MakeVariables | None = None
    network_make_variable: MakeVariable | None = None
    is_default: Literal[True] | None = None
    reference_nps: Nps | None = None
    check_bench: bool | None = None
    compilers: Compilers | None = None
    cpu_flags: list[CpuFlag] | None = None
    oses: list[OperatingSystem] | None = None

    @model_validator(mode="after")
    def _compilers_once(self) -> BuildProfileUpdate:
        _each_compiler_once(self.compilers)
        return self


class Fork(Model):
    """A member's fork, which their Dev Revisions come from."""

    username: str
    url: str


class Preset(Model):
    """A named set of test defaults on an Engine, applied on top of its defaults."""

    model_config = LAYER_HOLDER_CONFIG

    name: str
    settings: PresetSettings


class PresetCreate(Model):
    """A Preset to add, from its settings or from a test draft's Overrides. Overrides
    give their test-wide values and Dev's per-side ones: a Preset applies its per-side
    values to both sides, so it can't hold Base's own."""

    model_config = ConfigDict(extra="forbid")

    name: PresetName
    settings: PresetSettings | None = None
    overrides: SidedSettings | None = None

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if (self.settings is None) == (self.overrides is None):
            raise ValueError("Give a Preset's settings, or the Overrides to save as one.")
        return self


class PresetUpdate(Model):
    """A new name, or settings in place of the Preset's; those left out stay."""

    model_config = ConfigDict(extra="forbid")

    name: PresetName | None = None
    settings: PresetSettings | None = None


class EngineTests(Model):
    """How many tests have the Engine on their Dev side."""

    running: int
    queued: int
    total: int
    last_created_at: datetime | None


class Engine(Model):
    slug: str
    name: str
    repo_url: str | None
    default_base_ref: str
    # The speed time controls are scaled to, unless a Build profile sets its own.
    reference_nps: int
    build_profiles: list[BuildProfile]
    # Named sets of test defaults, by name.
    presets: list[Preset]
    # The members who may edit it, by username, whoever registered it first.
    owners: list[str]
    forks: list[Fork]
    # When its repo's read credential was last set; None for a public repo. The
    # credential itself is never shown.
    credential_set_at: datetime | None
    # Archived Engines are read-only, apart from unarchiving, and take no new tests.
    archived_at: datetime | None
    tests: EngineTests
    # How workers run its own datagen, with `{exe}`, `{games}`, `{out}`, `{seed}` and
    # `{extra}` in it; None takes no Datagen runs.
    datagen_command: str | None
    # What fills the command's `{extra}` in a Datagen run that gives none of its own.
    datagen_extra_args: str
    # The Build profile a Datagen run builds unless it says otherwise; None for the
    # Engine's default one.
    datagen_build_profile: str | None

    def public_view(self) -> Engine:
        if self.credential_set_at is None:
            return self
        return self.model_copy(update={"repo_url": None, "forks": []})


class EnginePage(Page[Engine]):
    pass


class EngineDefaultsView(Model):
    """An Engine's defaults and the instance test values it inherits."""

    settings: SidedSettings
    inherited: InstanceDefaults


BookName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
# How many plies of each PGN game to play from the Book.
BookPlies = Annotated[int, Field(ge=1, le=1000)]


class BookTest(Model):
    """A test that is queued, running or paused with a Book, which keeps the Book from
    being deleted."""

    id: int
    # The author's title; empty if they gave none.
    title: str
    state: TestState


class BookDefault(Model):
    """Defaults that name a Book, which keep it from being deleted: the instance's or an
    Engine's for a test type, or an Engine's Preset."""

    kind: DefaultKind
    # The test type of the instance's or the Engine's defaults; None for a Preset.
    type: TestType | None
    # The Engine, by slug, for its defaults or a Preset; None for the instance's.
    engine: str | None
    # The Preset's name; None for other defaults.
    preset: str | None


class Book(Model):
    """An instance-wide set of openings, identified by the SHA-256 of its plain text."""

    sha256: str
    # Tests may choose only a live Book.
    state: BookState
    name: str
    variant: BookVariant
    format: BookFormat
    # Openings it holds: EPD lines or PGN games.
    positions: int
    # Bytes of plain text.
    size: int
    # PGN only: how many plies of each game to play; None plays every move given.
    plies: int | None
    # The name of the file uploaded, if the uploader gave one.
    filename: str | None
    # Who added it, by username.
    added_by: str
    added_at: datetime
    # Who deleted it, by username, and when; None while it isn't deleted.
    deleted_by: str | None
    deleted_at: datetime | None
    # The queued, running and paused tests that open from it, by ID: it may not be
    # deleted while there are any.
    in_use_by: list[BookTest]
    # The defaults that name it: it may not be deleted while there are any.
    defaults: list[BookDefault]


class BookPage(Page[Book]):
    pass


class BookUpload(BaseModel):
    """What the member says about a Book they upload, sent as query parameters beside
    the file in the request body."""

    model_config = ConfigDict(extra="forbid")

    name: BookName
    variant: BookVariant
    plies: BookPlies | None = None
    # The uploaded file's name, kept to say where the Book came from.
    filename: Annotated[str, StringConstraints(max_length=255)] | None = None


NetworkName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class NetworkTestUse(Model):
    """A test that is queued, running or paused with a Network, which keeps the Network
    from being deleted."""

    id: int
    # The author's title; empty if they gave none.
    title: str
    state: TestState
    # The sides that play the Network.
    sides: list[Side]


class Network(Model):
    """An Engine's weights file, identified by the SHA-256 of the file as uploaded."""

    sha256: str
    # Tests may choose only a live Network.
    state: NetworkState
    # Unique within its Engine, in any case.
    name: str
    # Whether each side of a new test uses it unless something else picks a Network. An
    # Engine has at most one default, which is live.
    is_default: bool
    # Bytes, as uploaded.
    size: int
    # The name of the file uploaded, if the uploader gave one.
    filename: str | None
    # Who added it, by username.
    added_by: str
    added_at: datetime
    # Who deleted it, by username, and when; None while it isn't deleted.
    deleted_by: str | None
    deleted_at: datetime | None
    # The live tests that play it, which keep it from being deleted, as being the default
    # and the Presets that name it do.
    in_use_by: list[NetworkTestUse]
    # The names of the Engine's Presets that name it.
    presets: list[str]


class NetworkPage(Page[Network]):
    pass


class NetworkFilters(Paging):
    # True lists only deleted Networks, false only the others; left out lists both.
    deleted: bool | None = None


NetworkFiltersQuery = Annotated[NetworkFilters, Query()]


class DefaultNetworkChoice(BaseModel):
    """The Network to make an Engine's default, by hash, or null for none."""

    model_config = ConfigDict(extra="forbid")

    sha256: str | None


class DefaultNetwork(Model):
    """An Engine's default Network, or null if it has none."""

    network: Network | None


class NetworkUpload(BaseModel):
    """What an Owner says about a Network they upload, sent as query parameters beside
    the file in the request body."""

    model_config = ConfigDict(extra="forbid")

    name: NetworkName
    # The uploaded file's name, kept to say where the Network came from.
    filename: Annotated[str, StringConstraints(max_length=255)] | None = None


class EngineFilters(Paging):
    # True lists only archived Engines, false only the others; left out lists both.
    archived: bool | None = None


EngineFiltersQuery = Annotated[EngineFilters, Query()]


class EngineCreate(BuildSettings):
    """An Engine to register. Its build settings are its default Build profile's;
    `reference_nps` is the Engine's own, which that profile falls back to."""

    name: EngineName
    repo_url: RepoUrl
    default_base_ref: Ref = "main"
    reference_nps: Nps = 1_000_000
    # A private repo's read credential. Setting one needs a session, not an API token,
    # and `confirm_unverified` unless it is verified read-only.
    credential: Credential | None = None
    confirm_unverified: bool = False


class EngineUpdate(Model):
    """The settings to change; those left out stay. A new slug leaves the old one leading
    to the Engine. A new repo URL is cloned before it is saved. `datagen_command` null
    takes no more Datagen runs, and `datagen_build_profile` null leaves them the default
    Build profile."""

    model_config = ConfigDict(extra="forbid")

    name: EngineName | None = None
    slug: Slug | None = None
    repo_url: RepoUrl | None = None
    default_base_ref: Ref | None = None
    reference_nps: Nps | None = None
    datagen_command: DatagenCommand | None = None
    datagen_extra_args: DatagenArguments | None = None
    datagen_build_profile: ProfileName | None = None


class CredentialSet(Model):
    credential: Credential
    # Save it even though it couldn't be verified as read-only.
    confirm_unverified: bool = False


class ForkSet(Model):
    url: RepoUrl


class OwnerAdd(Model):
    username: Username


class Revision(Model):
    """One side's Revision: the ref as typed and the commit it was pinned to."""

    ref: str
    sha: str
    # The bench its workers must report; None until the first worker reports one, when
    # the Build profile doesn't check benches against the commit.
    bench: int | None
    # The author typed the bench, rather than it coming from the commit or a worker.
    bench_typed: bool

    def public_view(self) -> Revision:
        return self.model_copy(
            update={"ref": short_commit_ref(self.ref, self.sha), "sha": self.sha[:8]}
        )


class ResolvedRevision(Model):
    """A ref pinned to the commit it names now, with the bench of the commit's last
    `Bench:` line, if it has one."""

    ref: str
    sha: str
    bench: int | None
    # Whether it came from the caller's fork rather than the Engine's repo.
    from_fork: bool


class RevisionQuery(BaseModel):
    ref: Ref
    # Resolve it as a Dev Revision of the caller's: in their fork first, if they saved
    # one, then in the Engine's repo.
    fork: bool = False


RevisionQueryParams = Annotated[RevisionQuery, Query()]


class TestResults(Model):
    """Totals over every reported pair, from Dev's point of view."""

    games: int
    wins: int
    losses: int
    draws: int
    # Finished pairs by Dev's points: LL, LD, WL+DD, WD, WW.
    pentanomial: list[int]


class Estimate(Model):
    """A value ± the half-width of its 95% confidence interval."""

    value: float
    error: float


class SprtSettings(Model):
    """An SPRT's hypotheses H0: Elo = elo0 and H1: Elo = elo1, its error rates, and the
    Wald bounds on the LLR they give: below `lower` it fails, above `upper` it passes."""

    elo0: float
    elo1: float
    model: EloModel
    # The chance of passing at elo0.
    alpha: float
    # The chance of failing at elo1.
    beta: float
    lower: float
    upper: float


@with_config(ConfigDict(extra="forbid"))
class SpsaParameterSettings(SpsaParameter):
    """A tuned parameter as the test was created with it, and the constants derived for
    it then: c_k = c / k^gamma and a_k = a / (A + k)^alpha."""

    c: float
    a: float


class SpsaSettings(Model):
    """An SPSA test's schedule, fixed at creation, its settings named as the defaults
    stack names them. One Iteration is one game pair."""

    iterations: int
    spsa_alpha: float
    spsa_gamma: float
    a_ratio: float
    # A, in Iterations: the A-ratio times the Iterations.
    a_offset: float
    # None for the automatic size.
    pairs_per_perturbation: int | None
    parameters: list[SpsaParameterSettings]


class SpsaParameterProgress(Model):
    """A tuned parameter as the test has it now."""

    name: str
    # θ: the value the test has tuned the parameter to so far, before rounding.
    value: float
    # The magnitude c_k the next Perturbation nudges it by, at least 0.5 for an integer
    # parameter; at the last Iteration once the test has played them all.
    c: float


class SpsaProgress(Model):
    """How far an SPSA test has tuned: the Iterations played in accepted Perturbations
    and each parameter, in the order of the test's `spsa.parameters`."""

    iterations: int
    # The samples in its history: a copy holding fewer has missed some.
    samples: int
    parameters: list[SpsaParameterProgress]


class SprtEta(Model):
    """Where a running SPRT is heading, if Dev keeps scoring as it has so far."""

    pass_probability: float
    remaining_pairs: float


class SprtStats(Model):
    """An SPRT's log-likelihood ratio and its median-unbiased Elo."""

    llr: float
    # Median-unbiased logistic Elo, whatever the bounds' model, with its 95% interval.
    elo: float
    elo_low: float
    elo_high: float
    los: float
    # None once the test has finished.
    eta: SprtEta | None


class TestStats(Model):
    """What the results say about Dev against Base. Every pair counts, as Fishtest does."""

    pairs: int
    # Logistic Elo under a normal approximation.
    elo: Estimate
    # Likelihood of superiority: the chance Dev is stronger than Base.
    los: float
    # Normalised Elo, whose error allows for the uncertainty in the spread.
    nelo: Estimate
    # SPRT tests only.
    sprt: SprtStats | None


class GameEndings(Model):
    """How the games in the test's results ended, by fastchess's termination. Every one
    is a normal result: a crash (`disconnect`) or a stall loses the game, as a time
    forfeit or an illegal move does."""

    normal: int
    adjudication: int
    time_forfeit: int
    illegal_move: int
    # The engine's process exited: a crash.
    disconnect: int
    # The engine stopped answering.
    stall: int
    interrupted: int


class TestBook(Model):
    """A test's Book as it was when the test was created."""

    sha256: str
    name: str
    format: BookFormat
    variant: BookVariant
    # PGN only: how many plies of each game to play; None plays every move given.
    plies: int | None


class TestNetwork(Model):
    """A side's Network, or a Datagen run's, by the hash the test or run was created with.
    Its name is the Network's own, from its Engine."""

    sha256: str
    name: str


# What a Datagen run may ask for: the target's cap keeps its Training data under about
# half a terabyte, and its Chunks countable.
TargetPositions = Annotated[int, Field(ge=1, le=100_000_000_000)]
GamesPerChunk = Annotated[int, Field(ge=1, le=MAX_GAMES_PER_CHUNK)]


class DatagenRunCreate(Model):
    """A Datagen run to create: an Engine, by slug, one Revision of it, and how many
    positions its Training data should reach."""

    model_config = ConfigDict(extra="forbid")

    engine: str
    ref: Ref
    # Left out, it is read from the commit, if the Build profile checks benches.
    bench: Bench | None = None
    # One of the Engine's Networks, by hash, or null for none. Left out, its default one.
    network: Sha256 | None = None
    # Left out, the Engine's Build profile for datagen, or else its default one.
    build_profile: ProfileName | None = None
    target_positions: TargetPositions
    # Fixed for the run's life. 250 games take one thread about 5 minutes.
    games_per_chunk: GamesPerChunk = 250
    # Left out, the Engine's; empty for none.
    extra_args: DatagenArguments | None = None
    # As a test's, and only approvers may give others. An Engine's defaults for them are
    # its tests', so a run doesn't take them.
    priority: Priority = DEFAULT_PRIORITY
    throughput: Throughput = DEFAULT_THROUGHPUT


class DatagenRunUpdate(Model):
    """The settings a Datagen run may change until it ends. Its games per Chunk never do.
    Each applies from the run's next Batch, but the target at once: a run that already has
    that many positions finishes. Only approvers may change its priority or throughput."""

    model_config = ConfigDict(extra="forbid")

    priority: Priority | None = None
    throughput: Throughput | None = None
    target_positions: TargetPositions | None = None
    # Empty for none.
    extra_args: DatagenArguments | None = None


class DatagenBlock(Model):
    """Why a worker is shut out of a Datagen run, until it restarts or someone retries it."""

    worker_id: uuid.UUID
    # The worker's name, and the member whose worker token it connects with.
    worker: str
    owner: str
    reason: DatagenBlockReason
    # A bench mismatch: the bench expected (None when the run had none yet and the threads
    # disagreed) and the one each thread reported.
    expected: int | None
    reported: list[int] | None
    # What went wrong, for any other reason. A failed build, bench or datagen also has a log:
    # `GET /datagen-runs/{run_id}/workers/{worker_id}/log`.
    detail: str | None
    # A file the worker couldn't fetch, or whose SHA-256 didn't match: its SHA-256.
    file: str | None
    since: datetime

    def public_view(self) -> DatagenBlock:
        # As a test's Block: worker-reported details may contain paths or a log excerpt.
        return self.model_copy(
            update={"worker": public_worker_name(self.owner, self.worker_id), "detail": None}
        )


class DatagenLog(Model):
    """The end of what a failed build, bench or datagen printed, at most 64 KB."""

    log: str


class DatagenRun(Model):
    """Work that has workers play an Engine's own self-play games, in Chunks, and keeps
    their positions as Training data. It is scheduled like a Test but is not one."""

    id: int
    state: TestState
    engine: str
    author: str
    revision: Revision
    # By its name when the run was created.
    build_profile: str
    network: TestNetwork | None
    # It finishes once its accepted Chunks hold this many positions.
    target_positions: int
    games_per_chunk: int
    extra_args: str
    priority: int
    throughput: int
    # Its accepted Chunks, the games and positions they hold, and their size in bytes,
    # which is the length of the Training data's file: 0 once that is deleted.
    chunks: int
    games: int
    positions: int
    data_bytes: int
    data_deleted: bool
    # Why the instance paused it; None unless it is paused, or when someone paused it.
    pause_reason: DatagenPauseReason | None
    # The workers playing it now.
    workers: int
    # About how long until its positions reach the target, at its positions per game so
    # far and the recent pace of the threads playing it (ADR 0004). None before its first
    # Chunk, while no worker is playing it and once it has ended.
    eta_seconds: float | None
    # The workers Blocked from it, the first Blocked first.
    blocks: list[DatagenBlock]
    # What its state, and whether it has Training data, let its author and approvers do to it.
    actions: list[DatagenAction]
    created_at: datetime
    finished_at: datetime | None

    def public_view(self, *, private: bool) -> DatagenRun:
        """What visitors see; `private` for a run of a private repository."""
        return self.model_copy(
            update={
                "revision": self.revision.public_view() if private else self.revision,
                "blocks": [block.public_view() for block in self.blocks],
                "actions": [],
            }
        )


class DatagenRunPage(Page[DatagenRun]):
    pass


class TestPgns(Model):
    """What is kept of a test's games: those its workers uploaded so far, which download
    as one gzip file, or that retention deleted them."""

    games: int
    bytes: int
    deleted: bool


class Test(Model):
    model_config = LAYER_HOLDER_CONFIG

    id: int
    type: TestType
    state: TestState
    # Dev's Engine, by slug.
    engine: str
    base_engine: str
    author: str
    dev: Revision
    base: Revision
    # Each side's Build profile, by name.
    dev_profile: str
    base_profile: str
    # The time control at Reference NPS; each worker plays it scaled by its NPS factor.
    tc: str
    reference_nps: int
    scale_method: ScaleMethod
    # Each side's engine's threads, and so the threads one game takes.
    dev_threads: int
    base_threads: int
    # None for tests created before Hash was snapshotted.
    dev_hash: int | None
    base_hash: int | None
    dev_options: str
    base_options: str
    # The pieces of Syzygy tables a worker needs; None for none.
    syzygy: int | None
    # Resignation and evaluation-based draw adjudication; None when disabled.
    resign: ResignAdjudication | None
    draw: DrawAdjudication | None
    # The Book its games open from, as it was at creation; None for none.
    book: TestBook | None
    # Each side's Network, from its own Engine; None for none, as for every test created
    # before Networks.
    dev_network: TestNetwork | None
    base_network: TestNetwork | None
    # Whether its workers upload their games; `pgns` says what is kept of them.
    save_pgns: bool
    pgns: TestPgns
    # Workers play only the highest priority they may; tests of one priority share
    # their workers' threads by throughput.
    priority: int
    throughput: int
    # Every game a Fixed-games test plays; the most an SPRT test may play, or None
    # when it plays until its verdict.
    games: int | None
    # SPRT tests only.
    sprt: SprtSettings | None
    # SPSA tests only: the schedule fixed at creation, and how far it has got.
    spsa: SpsaSettings | None
    spsa_progress: SpsaProgress | None
    # Set when an SPRT's LLR crosses a bound. Its results and stats then stay as they
    # were at that moment.
    verdict: Verdict | None
    results: TestResults
    # How the games in `results` ended.
    endings: GameEndings
    # None until the first pair finishes.
    stats: TestStats | None
    # SPRT tests only: up to about 50 LLRs from its history, oldest first and evenly
    # spaced by report, always ending with the latest, for the dashboard's trend line.
    llr_trend: list[float] | None
    # Fixed-games tests that haven't ended only: up to about 50 points of their history,
    # sampled as `llr_trend` is, for the dashboard's Elo chart. None before the first.
    elo_trend: list[EloTrendPoint] | None
    # The workers playing it now.
    workers: int
    # Some worker is Blocked from it by a failed build, and no worker has built it.
    build_failing: bool
    # About how long until it finishes, at the pace of the workers playing it (ADR
    # 0004). None when no worker is, once it has finished, and for an SPRT before
    # SPRT_ETA_MIN_PAIRS pairs.
    eta_seconds: float | None
    # The defaults stack as it resolved at creation: the layer that gave each setting,
    # by path (`tc`, `dev.threads`); the author's Overrides as given, even those equal
    # to the default; and the Preset chosen. Empty for tests from before the stack.
    sources: dict[SettingPath, Source]
    overrides: SidedSettings
    preset: str | None
    # The author's own words; empty if they gave none.
    title: str
    description: str
    # What its state allows, in the order the test page shows them. Each also needs the
    # viewer to be its author or an approver, and `edit`, of priority or throughput, an
    # approver.
    actions: list[TestAction]
    created_at: datetime
    finished_at: datetime | None

    def public_view(self, *, private_dev: bool, private_base: bool) -> Test:
        return self.model_copy(
            update={
                "dev": self.dev.public_view() if private_dev else self.dev,
                "base": self.base.public_view() if private_base else self.base,
                "actions": [],
            }
        )


class TestPage(Page[Test]):
    pass


# Why a worker is disabled, as whoever disables it gives it.
DisableReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class DisableWorker(Model):
    reason: DisableReason


class WorkerDisabled(Model):
    """Why a worker gets no work: who disabled it, when and why. Only `level` may
    re-enable it: its owner, or an approver."""

    reason: str
    # The member who disabled it.
    by: str
    level: DisableLevel
    since: datetime


class TestWorkerStatus(enum.StrEnum):
    """Playing a Batch of the test now, idle on it, or Blocked from it."""

    PLAYING = "playing"
    IDLE = "idle"
    BLOCKED = "blocked"


class Block(Model):
    """Why a worker is shut out of a test, until it restarts or someone retries it."""

    reason: BlockReason
    # A bench mismatch: the side, the bench expected (None when the side had none yet
    # and the slots disagreed) and each slot's reported bench.
    side: Side | None
    expected: int | None
    reported: list[int] | None
    # A failed bench or build: the side, and what went wrong in `detail`. A failed
    # build's log is `GET /tests/{test_id}/workers/{worker_id}/build-log`.
    detail: str | None
    # A file the worker couldn't fetch, or whose SHA-256 didn't match: its SHA-256, and
    # what went wrong in `detail`.
    file: str | None
    # Too slow: the worker's NPS factor, over the instance's limit.
    nps_factor: float | None
    # Too many time losses: its time forfeits and games on the test.
    time_forfeits: int | None
    games: int | None
    since: datetime

    def public_view(self) -> Block:
        # Worker-reported details may contain paths or a build log excerpt.
        return self.model_copy(update={"detail": None})


class BuildLog(Model):
    """Why a worker failed to build one side of a test, with the end of its output."""

    # The worker's name.
    worker: str
    side: Side
    # What went wrong, such as `make -j exited with 2`.
    error: str
    # The last 64 KB of the build's output.
    log: str
    since: datetime


class TestWorker(Model):
    """A worker that has played the test, or is Blocked from it."""

    id: uuid.UUID
    name: str
    # The member whose worker token it connects with.
    owner: str
    cpu: str | None
    threads: int
    # From its latest bench on the test; None before its first.
    nps_factor: float | None
    # The compiler it last built the test with, such as `gcc 15.2.0`, even if the build
    # failed; each side's, such as `Dev gcc 15.2.0, Base clang 18.1.3`, when they differ.
    compiler: str | None
    # Pairs it finished for the test.
    pairs: int
    status: TestWorkerStatus
    block: Block | None
    # Set while it is disabled on the instance.
    disabled: WorkerDisabled | None
    last_report_at: datetime | None

    def public_view(self) -> TestWorker:
        return self.model_copy(
            update={
                "name": public_worker_name(self.owner, self.id),
                "block": None if self.block is None else self.block.public_view(),
            }
        )


class TestWorkers(Model):
    """A test's workers table: Blocked workers first, then by latest report, newest first."""

    workers: list[TestWorker]


class StoredFiles(Model):
    """What one kind of file takes on disk."""

    # The files live records name, each once.
    bytes: int
    # Files no live record names, such as a deleted record's file that stayed behind.
    orphaned_files: int
    orphaned_bytes: int


class DiskSpace(Model):
    """A disk's size and the space free on it, in bytes."""

    total_bytes: int
    # What the instance may still use, leaving out any space reserved for the system.
    free_bytes: int


class InstanceStorage(Model):
    """What the instance stores under `/data` for each kind of file, and the disk it is on."""

    # The plain text of live Books.
    books: StoredFiles
    # Live Networks' files as they were uploaded.
    networks: StoredFiles
    # Saved PGNs, gzip-compressed as their workers uploaded them.
    pgns: StoredFiles
    # The disk holding `/data`, whatever else is on it.
    disk: DiskSpace


class InstanceTotals(Model):
    """What the instance's workers are doing now."""

    # Workers seen within the instance's inactive threshold.
    workers_connected: int
    # Workers playing a Batch now, and the CPU threads their games take.
    workers_playing: int
    threads_busy: int
    # The CPU threads connected workers that aren't disabled play on, counted as
    # `threads_busy` counts them; a worker restricted to some Core classes offers only
    # theirs.
    threads_total: int
    # At the pace behind each test's ETA (ADR 0004).
    games_per_minute: float
    tests_running: int
    # Admins only, None for others: webhooks the instance turned off for failing.
    webhooks_auto_disabled: int | None


class EloTrendPoint(Model):
    """A test's logistic Elo and its 95% interval after some games: one point of a trend."""

    games: int
    elo: float
    low: float
    high: float


class Interval(Model):
    """A value and its 95% confidence interval, which need not be symmetric."""

    value: float
    low: float
    high: float


class ResultsPoint(Model):
    """The results after a report that finished new pairs: one point of a test's history."""

    at: datetime
    pairs: int
    # Logistic Elo under a normal approximation.
    elo: Estimate
    # SPRT tests only.
    llr: float | None
    # SPRT tests only: the median-unbiased logistic Elo, as in the stats block.
    sprt_elo: Interval | None


class SpsaSample(Model):
    """An SPSA test's parameters after an accepted Perturbation: one sample of its
    history, stamped with the Iterations played then, as the chart's x-axis."""

    iteration: int
    games: int
    at: datetime
    # θ, in the order of the test's `spsa.parameters`.
    values: list[float]


class TestHistory(Model):
    """How the results grew, oldest first: a point each time finished pairs were added,
    and for an SPSA test a sample each time a Perturbation was accepted."""

    points: list[ResultsPoint]
    # SPSA tests only; empty otherwise.
    samples: list[SpsaSample]


class TestUpdated(Model):
    """A test changed. `point` is its latest history point, None before any pair finishes,
    and `samples` the SPSA samples its latest accepted report added, so a repeated event
    adds nothing to a chart that already has them."""

    type: Literal["test.updated"] = "test.updated"
    test: Test
    point: ResultsPoint | None
    # SPSA tests only; empty otherwise and before the first accepted Perturbation.
    samples: list[SpsaSample]


class TestDeleted(Model):
    """A test was deleted, with its results."""

    type: Literal["test.deleted"] = "test.deleted"
    test_id: int


# What an event stream sends about a test.
TestEvent = Annotated[TestUpdated | TestDeleted, Field(discriminator="type")]


class WorkerUpdated(Model):
    """A worker connected, or its Blocks changed, in ways no test event shows. Refetch
    what you show of it."""

    type: Literal["worker.updated"] = "worker.updated"
    worker_id: uuid.UUID


class DatagenRunUpdated(Model):
    """A Datagen run changed, as when a Chunk of it was accepted."""

    type: Literal["datagen_run.updated"] = "datagen_run.updated"
    run: DatagenRun


# What the instance's event stream sends: every test's and Datagen run's events, and the
# workers'.
InstanceEvent = Annotated[
    TestUpdated | TestDeleted | DatagenRunUpdated | WorkerUpdated, Field(discriminator="type")
]


class SideValues(Model):
    # A field per side setting: one the stack resolves without a field here fails.
    model_config = ConfigDict(extra="forbid")

    profile: str
    # A Network of the side's Engine, by hash; None for none.
    network: str | None
    threads: int
    hash: Hash
    options: str


class DevValues(SideValues):
    # The Revision as typed; None in a preview of a draft without one.
    ref: str | None


class BaseValues(SideValues):
    # The Revision as typed, or its Engine's default Base ref; for an SPSA test, its one
    # configuration's, so None in a preview of a draft without one.
    ref: str | None


class EffectiveSettings(Model):
    """A draft's settings as resolved. The SPRT ones are None for other types, the SPSA
    ones for other types than SPSA, and `games` for SPSA tests."""

    # A field per setting in `defaults.SETTINGS`: one the stack resolves without a field
    # here fails the preview.
    model_config = ConfigDict(extra="forbid")

    tc: str
    # None for no maximum.
    games: int | None = None
    elo0: float | None = None
    elo1: float | None = None
    elo_model: EloModel | None = None
    alpha: float | None = None
    beta: float | None = None
    iterations: int | None = None
    spsa_alpha: float | None = None
    spsa_gamma: float | None = None
    a_ratio: float | None = None
    # None for the automatic size, and for other types.
    pairs_per_perturbation: int | None = None
    parameters: list[SpsaParameter] | None = None
    scale_method: ScaleMethod
    syzygy: int | None
    resign: ResignAdjudication | None
    draw: DrawAdjudication | None
    # The Book by hash; None for none.
    book: str | None
    save_pgns: bool
    priority: int
    throughput: int
    # Each side's settings; for an SPSA test, its one configuration's on both.
    dev: DevValues
    base: BaseValues
    # Not a setting of the stack: the Dev Build profile's, or its Engine's, which the
    # time control is at.
    reference_nps: int


class SettingLayer(Model):
    """A layer that gave a setting a value."""

    source: Source
    # "Instance", the Engine's name, the Preset's name, or "Override".
    label: str
    # Null where a setting allows none, such as "no maximum" games. JsonValue allows
    # null already; saying so puts it in the schema, so clients expect it.
    value: JsonValue | None
    # False for a Preset's Build profile that the side's Engine doesn't have, which that
    # side passes over for the layers below.
    applied: bool


class Notice(Model):
    """Something that resolved otherwise than its layers say, located like a validation
    issue at `settings` and the setting's path, without stopping the test."""

    loc: list[str | int]
    msg: str
    type: str


class TestPreview(Model):
    """What creating a draft now would give: each setting's effective value, the layer
    that gave it by path (`tc`, `dev.threads`, or `threads` for an SPSA test's one
    configuration), and every layer that gave one, lowest first."""

    settings: EffectiveSettings
    sources: dict[SettingPath, Source]
    stack: dict[SettingPath, list[SettingLayer]]
    notices: list[Notice]


class PreviewProblemDetail(ValidationProblemDetail):
    """A preview refused for its settings, with what it resolved besides: each setting
    that resolved, as a preview gives it, so a form can show the defaults beside the
    problems. None when the settings that resolved don't make a whole preview."""

    preview: TestPreview | None = None


class _SideOfDraft(Model):
    model_config = ConfigDict(extra="forbid")

    engine: str
    # In place of the commit's `Bench:` line.
    bench: Bench | None = None


class DraftSide(_SideOfDraft):
    """A side of a draft: its Engine by slug, its Revision, and optionally its Bench,
    which no layer ever gives. Base's Revision defaults to its Engine's default Base ref;
    Dev's is never a default, and a draft previews without one."""

    ref: Ref | None = None


class DevSide(_SideOfDraft):
    """The Dev side of a test to create, or an SPSA test's one configuration, whose
    Revision it needs."""

    ref: Ref


class _DraftFields(Model):
    model_config = ConfigDict(extra="forbid")

    type: TestType = TestType.FIXED_GAMES
    # Fixed-games and SPRT tests only.
    base: DraftSide | None = None
    # A Preset of Dev's Engine, or of an SPSA test's, by name.
    preset: PresetName | None = None
    overrides: DraftOverrides = Field(default_factory=DraftOverrides)
    clone_of: PositiveInt | None = Field(
        default=None,
        description="Source test ID for a clone. Its priority and throughput start from "
        "instance defaults unless the draft gives fresh Overrides.",
    )


class TestDraft(_DraftFields):
    """A test to preview. Every setting not overridden is resolved from the defaults:
    the instance's for the type, then each side's Engine's, then the Preset of Dev's
    Engine, if one is chosen. An Override equal to the default stays an Override.

    A Fixed-games or SPRT test gives `dev` and `base`, and each side's Overrides under
    `dev` and `base`. An SPSA test's Tuned configuration plays both
    sides: it gives `tuned`, and that configuration's Overrides without a side, such as
    `threads`, as a Preset does; its Engine's Dev defaults apply to it."""

    # Fixed-games and SPRT tests only.
    dev: DraftSide | None = None
    # SPSA tests only.
    tuned: DraftSide | None = None


class TestCreate(_DraftFields):
    """A test to create: a draft with its Dev Revision, or an SPSA test's one
    configuration's, which comes from the author's fork if they saved one that has it,
    and the author's own words, which no layer gives."""

    # Fixed-games and SPRT tests only.
    dev: DevSide | None = None
    # SPSA tests only.
    tuned: DevSide | None = None
    title: TestTitle = ""
    description: TestDescription = ""


class ClonedSide(Model):
    """A side of a cloned test as its draft gives it: its Engine by slug, its Revision
    (None for Base's when the original took its Engine's default Base ref) and its
    Bench, kept only when typed and its Revision still names the same commit."""

    engine: str
    ref: str | None
    bench: int | None


class TestClone(Model):
    """A test's draft, to create again: its type, Revisions, Preset, Overrides other
    than priority and throughput, and its author's words, in the shape a draft of its
    type takes. `original` holds each of the original's settings by path as a preview
    gives them (`tc`, `dev.threads`, `base.ref`, or `threads` for an SPSA test), and
    its Reference NPS, as created.
    `changed` lists, in that order, those the draft resolves otherwise now."""

    model_config = LAYER_HOLDER_CONFIG

    type: TestType
    # Fixed-games and SPRT tests; None for an SPSA test.
    dev: ClonedSide | None
    base: ClonedSide | None
    # An SPSA test's one configuration; None for other types.
    tuned: ClonedSide | None
    preset: str | None
    overrides: DraftOverrides
    title: str
    description: str
    original: dict[ClonedPath, JsonValue | None]
    changed: list[ClonedPath]


class TestUpdate(Model):
    """The settings a live test may change; nothing else changes after creation. Each
    applies from the test's next Batch."""

    model_config = ConfigDict(extra="forbid")

    priority: Priority | None = None
    throughput: Throughput | None = None


class WorkerToken(Model):
    id: int
    label: str
    created_at: datetime
    last_used_at: datetime | None


class WorkerTokenPage(Page[WorkerToken]):
    pass


class NewWorkerToken(WorkerToken):
    """A worker token just created. `token` is shown this once and never again."""

    token: str


class WorkerTokenCreate(Model):
    label: Annotated[str, Field(min_length=1, max_length=100)]


class ApiToken(Model):
    id: int
    label: str
    scope: TokenScope
    created_at: datetime
    # None for a token that never expires.
    expires_at: datetime | None
    last_used_at: datetime | None


class ApiTokenPage(Page[ApiToken]):
    pass


class NewApiToken(ApiToken):
    """An API token just created. `token` is shown this once and never again."""

    token: str


class ApiTokenCreate(Model):
    """A new API token. A read token may only GET; a write token may do all its member's
    role allows at the time. It expires after `expires_in_days`, or never for None."""

    label: Annotated[str, Field(min_length=1, max_length=100)]
    scope: TokenScope
    expires_in_days: Literal[30, 90, 365] | None = 90


class ApiTokenFilters(Paging):
    """One page of a member's API tokens that aren't revoked, expired ones included:
    the caller's own, or with `username` another member's, for admins."""

    username: str | None = None


ApiTokenFiltersQuery = Annotated[ApiTokenFilters, Query()]


class EligibilityFilters(BaseModel):
    """A test's requirements, as the test form would create it: each side's Engine and
    Build profile, the Engine's default unless given."""

    # Dev's Engine, and Base's when it differs.
    engine: str
    base_engine: str | None = None
    dev_profile: str | None = None
    base_profile: str | None = None
    dev_threads: Threads = 1
    base_threads: Threads = 1
    dev_hash: Hash | None = None
    base_hash: Hash | None = None
    syzygy: SyzygyPieces | None = None


EligibilityQuery = Annotated[EligibilityFilters, Query()]


class WorkerPins(Model):
    """The Engines an admin pinned a worker to, by slug: it plays only their tests. Empty,
    it plays any test."""

    engines: Annotated[list[str], Field(max_length=100)]


class UnmetRequirement(Model):
    requirement: Requirement
    # How the worker fails it, such as `Lacks the CPU flag avx2.`
    detail: str


class WorkerEligibility(Model):
    id: uuid.UUID
    name: str
    # The member whose worker token it connects with.
    owner: str
    os: OperatingSystem
    threads: int
    # Empty when it qualifies.
    unmet: list[UnmetRequirement]


class Eligibility(Model):
    """How many active workers, seen within the instance's inactive threshold, could play
    a test.
    Workers that qualify come first, then by name."""

    active: int
    qualifying: int
    workers: list[WorkerEligibility]


class AuditEntry(Model):
    """Who changed what, and when.

    The subject is labelled as it was at the time: a test by its Engine and Revisions,
    an account by its username. `details` holds what changed, by action, and never a
    secret's value."""

    id: int
    at: datetime
    # Who did it; None when the instance did, as when it Blocks a worker.
    actor: str | None
    # The label of the write token the change was made with, if any.
    token_label: str | None
    action: AuditAction
    subject_type: AuditSubject
    subject_id: str | None
    subject_label: str | None
    details: dict[str, JsonValue]


class AuditPage(Page[AuditEntry]):
    pass


class AuditFilters(Paging):
    """One page of the audit log, newest first, keeping entries with any of `action`, by
    the account called `actor`, about subjects of `subject_type` and `subject_id`."""

    action: list[AuditAction] = []
    actor: str | None = None
    subject_type: AuditSubject | None = None
    subject_id: Annotated[str, Field(max_length=64)] | None = None


AuditFiltersQuery = Annotated[AuditFilters, Query()]


class WorkerState(enum.StrEnum):
    PLAYING = "playing"
    IDLE = "idle"
    # Not seen within the instance's inactive threshold.
    OFFLINE = "offline"


class WorkerSection(enum.StrEnum):
    """The Workers table's sections: Playing and Idle workers, Disabled ones, whether
    seen lately or not, or Offline ones."""

    ACTIVE = "active"
    DISABLED = "disabled"
    OFFLINE = "offline"


class WorkerProblem(enum.StrEnum):
    # Its version differs from the instance's, whose worker protocol it still speaks, so
    # it keeps getting work: its owner turned auto-update off.
    OUT_OF_DATE = "out_of_date"
    # Its worker protocol version is no longer accepted: every call it makes is refused
    # until it is upgraded.
    NEEDS_UPGRADE = "needs_upgrade"
    # Blocked from at least one test.
    BLOCKED = "blocked"
    # Plays on cores of more than one Core class.
    MIXED_CORE_CLASSES = "mixed_core_classes"
    # Can't tell its Core classes or SMT siblings, or can't pin its games to CPUs.
    TOPOLOGY_UNKNOWN = "topology_unknown"
    # Its slowest slot benched over 15% below its fastest.
    UNEVEN_SPEED = "uneven_speed"
    # Its latest NPS factor is over the instance's slow-worker limit.
    TOO_SLOW = "too_slow"


class WorkerFilters(Paging):
    """One page of a section of the Workers table: Playing workers first, then Idle, each
    by name; Disabled workers by name; Offline workers most recently seen first.
    `mine` keeps the signed-in member's own."""

    section: WorkerSection = WorkerSection.ACTIVE
    mine: bool = False


WorkerFiltersQuery = Annotated[WorkerFilters, Query()]


class WorkerTest(Model):
    """A test as the worker pages name it."""

    id: int
    type: TestType
    state: TestState
    verdict: Verdict | None
    # The author's title; empty if they gave none.
    title: str
    # Dev's Engine and Revision, and Base's Revision.
    engine: str
    dev_ref: str
    base_ref: str
    # An SPSA test's number of tuned parameters; None for other types.
    spsa_parameters: int | None


class WorkerCoreClass(Model):
    """Physical cores of one speed, and how many the worker plays on."""

    # As its probe names it, such as `P-cores` or `Performance`.
    name: str
    cores: int
    # Logical CPUs: more than `cores` with SMT.
    cpus: int
    in_use: int
    # Its logical CPUs; None where the OS gives only counts (macOS).
    cpu_list: list[int] | None


class WorkerRow(Model):
    """A row of the Workers table."""

    id: uuid.UUID
    name: str
    # The member whose worker token it connects with, and that token's label.
    owner: str
    token_label: str | None
    token_revoked: bool | None
    state: WorkerState
    # The test it plays now, and how many live Batches of it: one on each of its Lanes. An
    # Offline worker may still hold some.
    current_test: WorkerTest | None
    live_batch_count: int
    cpu: str | None
    os: OperatingSystem
    arch: str
    # The game slots it plays on, one thread each.
    threads: int
    # Fastest first; empty from a worker too old to send them.
    core_classes: list[WorkerCoreClass]
    # Its latest bench's mean nodes per second over its slots; None before its first.
    bench_nps: float | None
    version: str
    # Its version differs from the instance's.
    out_of_date: bool
    # Games it finished in the last 7 days.
    games_7d: int
    last_seen_at: datetime
    # The tests it is Blocked from.
    block_count: int
    problems: list[WorkerProblem]
    # Set while it is disabled: it gets no work.
    disabled: WorkerDisabled | None

    def public_view(self) -> Self:
        return self.model_copy(
            update={
                "name": public_worker_name(self.owner, self.id),
                "token_label": None,
                "token_revoked": None,
            }
        )


class WorkerPage(Page[WorkerRow]):
    pass


class WorkerTotals(Model):
    """The whole fleet at a glance."""

    # Connected: seen within the instance's inactive threshold.
    connected: int
    playing: int
    # The CPU threads the games being played take.
    threads_busy: int
    # Connected workers Blocked from at least one test.
    blocked: int
    # Connected workers on another version that still get work.
    out_of_date: int
    # Connected workers on a worker protocol version the instance refuses.
    needs_upgrade: int
    server_version: str


class WorkerBlock(Model):
    """A test the worker is Blocked from."""

    test: WorkerTest
    block: Block
    # Its failed build's log is at `GET /tests/{test_id}/workers/{worker_id}/build-log`.
    build_log: bool
    # Whether the signed-in member may retry it.
    may_retry: bool

    def public_view(self) -> WorkerBlock:
        return self.model_copy(
            update={
                "block": self.block.public_view(),
                "build_log": False,
                "may_retry": False,
            }
        )


class WorkerBatchStatus(enum.StrEnum):
    # Every pair finished.
    FINISHED = "finished"
    # Its lease ran out before every pair finished, and the rest went back to the test.
    EXPIRED = "expired"
    # Ended early because the worker was Blocked from its test; the rest went back.
    BLOCKED = "blocked"
    # Ended early because its test was paused or closed, or its worker disabled.
    STOPPED = "stopped"
    # Left for a newer Batch, as after a restart; the rest go back once its lease runs out.
    SUPERSEDED = "superseded"


class WorkerBatchProgress(Model):
    """What the worker page shows of any Batch, live or not."""

    id: int
    test: WorkerTest
    pairs: int
    finished_pairs: int
    # From Dev's point of view, over its finished pairs.
    wins: int
    losses: int
    draws: int
    created_at: datetime
    reported_at: datetime | None


class WorkerBatch(WorkerBatchProgress):
    """A Batch the worker no longer plays."""

    status: WorkerBatchStatus


class LiveBatch(WorkerBatchProgress):
    """A Batch the worker holds a live lease on, and the Lane it plays it on."""

    # The Lane's game slots, the CPU threads it takes, idle ones included, and which CPUs
    # they are; None where the worker can't pin.
    slots: int
    threads: int
    cpu_list: list[int] | None
    # Each report extends it; once it runs out, the unfinished pairs go back to the test.
    lease_expires_at: datetime


class Contribution(Model):
    """The Test games a worker finished, by the time of each Batch's latest report."""

    games: int
    games_7d: int
    games_30d: int
    # The threads playing each Batch, a Datagen run's too, times the time from handing it
    # out to its latest report.
    cpu_hours: float
    # The last 30 days', oldest first, ending today (UTC).
    games_per_day: list[int]


class LeaderboardRow(Model):
    """A member's contribution: the Test games their workers finished, by the time of each
    Batch's latest report, and what they made."""

    username: str
    role: Role
    status: UserStatus
    # Their workers seen within the instance's inactive threshold.
    active_workers: int
    games: int
    games_7d: int
    games_30d: int
    # As a worker's, Datagen runs included.
    cpu_hours: float
    # The tests they wrote and the Engines they own, archived ones included.
    tests: int
    engines: int
    joined_at: datetime


class LeaderboardPage(Page[LeaderboardRow]):
    # The deactivated members, whether or not the page lists them.
    deactivated: int


class LeaderboardFilters(Paging):
    """One page of the Leaderboard, by games over the last 30 days, then all time, then
    username. Members awaiting approval never show; deactivated ones only with
    `deactivated`."""

    deactivated: bool = False


LeaderboardFiltersQuery = Annotated[LeaderboardFilters, Query()]


class TokenContribution(Model):
    """What a member's workers connecting with one worker token contributed. The user
    page shows a token by its label and totals only."""

    id: int
    label: str
    # Every worker that connected with it, offline ones included.
    workers: int
    games: int
    cpu_hours: float


class OwnedEngine(Model):
    slug: str
    name: str
    archived: bool


class UserProfile(LeaderboardRow):
    """A user page: their Leaderboard row, positions generated, contribution per worker
    token, their workers and the Engines they own."""

    # Their games on each of the last 30 days, oldest first, ending today (UTC).
    games_per_day: list[int]
    # In the accepted Chunks their workers played, Training data since deleted included.
    positions: int
    # Their tokens not revoked, and revoked ones that connected workers; most games first.
    tokens: list[TokenContribution]
    # Active workers first, as the Workers table sorts them, then the others by when they
    # were last seen.
    workers: list[WorkerRow]
    owned_engines: list[OwnedEngine]


class SlotSpeed(Model):
    """One game slot's latest bench: the mean of Dev's and Base's nodes per second."""

    nps: float
    # Benched over 15% below the worker's fastest slot, which makes its speed uneven.
    slow: bool


class SlotSpeeds(Model):
    """A worker's latest bench on each slot."""

    # In slot order.
    slots: list[SlotSpeed]
    mean: float
    # The slowest slot's shortfall from the fastest, as a fraction.
    spread: float


class WorkerDetail(WorkerRow):
    """The worker page."""

    created_at: datetime
    # Logical CPUs and memory, if it could tell.
    cpus: int | None
    ram_mb: int | None
    syzygy: int | None
    # Tools and compilers it found, with their versions.
    tools: dict[str, str]
    # The CPU flags any of its compilers may use.
    cpu_flags: list[str]
    # The logical CPUs it plays on, slot i on the i-th; None where it can't pin.
    cpu_list: list[int] | None
    topology_known: bool
    # Its latest bench's speed on each slot; None before it benches on its current
    # slots.
    slot_speeds: SlotSpeeds | None
    blocks: list[WorkerBlock]
    # Whether the signed-in member may retry every Block at once.
    may_retry_all: bool
    # Whether the signed-in member may disable it, or disable it at a higher level than
    # it is, and whether they may re-enable it.
    may_disable: bool
    may_enable: bool
    contribution: Contribution
    # Every live Batch it holds, in the order of its Lanes' CPUs.
    live_batches: list[LiveBatch]
    # The 10 newest of its other Batches, newest first.
    batches: list[WorkerBatch]

    def public_view(self) -> Self:
        return (
            super()
            .public_view()
            .model_copy(
                update={
                    "blocks": [block.public_view() for block in self.blocks],
                    "may_retry_all": False,
                    "may_disable": False,
                    "may_enable": False,
                }
            )
        )


WebhookName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
WebhookUrl = Annotated[HttpUrl, Field(max_length=2048)]


def _subscribable(types: list[WebhookEventType] | None) -> list[WebhookEventType] | None:
    if types is not None and WebhookEventType.WEBHOOK_TEST in types:
        raise ValueError("webhook.test is sent only by Send test event")
    return None if types is None else list(dict.fromkeys(types))


class Webhook(Model):
    """An instance-wide webhook. Its Engine filter applies to `test.*` and `datagen_run.*`
    events, and its test-type filter to `test.*` events only; empty means any."""

    id: int
    name: str
    url: str
    format: WebhookFormat
    event_types: list[WebhookEventType]
    # By slug.
    engines: list[str]
    test_types: list[TestType]
    enabled: bool
    # Set when the instance turned it off after FAILING_LIMIT of only failed
    # deliveries, until an admin turns it back on.
    auto_disabled_at: datetime | None
    created_at: datetime


class NewWebhook(Webhook):
    # Its signing secret, shown once: Generic JSON deliveries are signed with it.
    secret: str


class WebhookSecret(Model):
    """A webhook's new signing secret, shown once. The old one stops working at once."""

    secret: str


class WebhookPage(Page[Webhook]):
    pass


class WebhookCreate(Model):
    name: WebhookName
    url: WebhookUrl
    format: WebhookFormat = WebhookFormat.JSON
    # Every `test.*` and `datagen_run.*` event if not given.
    event_types: list[WebhookEventType] | None = None
    engines: list[Slug] = []
    test_types: list[TestType] = []
    enabled: bool = True

    @model_validator(mode="after")
    def _check_types(self) -> Self:
        self.event_types = _subscribable(self.event_types)
        return self


class WebhookUpdate(Model):
    """What to change; what is left out stays. Turning an auto-disabled webhook back on
    clears its badge."""

    name: WebhookName | None = None
    url: WebhookUrl | None = None
    format: WebhookFormat | None = None
    event_types: list[WebhookEventType] | None = None
    engines: list[Slug] | None = None
    test_types: list[TestType] | None = None
    enabled: bool | None = None

    @model_validator(mode="after")
    def _check_types(self) -> Self:
        self.event_types = _subscribable(self.event_types)
        return self


class WebhookAttempt(Model):
    at: datetime
    # None when no response came: it timed out or couldn't connect.
    status_code: int | None
    # The start of the response body, or what went wrong.
    snippet: str


class WebhookDelivery(Model):
    """One event's delivery to a webhook, newest first in its delivery log."""

    id: int
    event_id: uuid.UUID
    type: WebhookEventType
    state: DeliveryState
    created_at: datetime
    # When it is tried next, while pending.
    next_attempt_at: datetime | None
    # The latest attempt's response code and snippet.
    status_code: int | None
    snippet: str | None
    attempts: list[WebhookAttempt]


class WebhookDeliveryPage(Page[WebhookDelivery]):
    pass


# The payloads webhooks deliver. Generic JSON webhooks get an envelope per event type;
# each envelope's `data` holds full API-model snapshots, as they were when the event was
# first sent, and the UI page's `url`.


class TestEventData(Model):
    test: Test
    # The test's page.
    url: str


class TestFinishedData(TestEventData):
    # Its result as people read it: the verdict and LLR, or the Elo.
    result: str


class TestControlData(TestEventData):
    # Who paused, resumed or stopped it.
    by: str


class TestStoppedData(TestControlData):
    # How it was stopped: finished by hand or cancelled.
    action: Literal["finish", "cancel"]


class TestProblemData(TestEventData):
    """A worker was Blocked from the test. `test.build_failing` says whether the test now
    shows "Build failing"."""

    problem: Literal["worker_blocked"]
    worker: str
    reason: BlockReason


class DatagenRunEventData(Model):
    run: DatagenRun
    # The run's page.
    url: str


class DatagenRunControlData(DatagenRunEventData):
    # Who resumed or stopped it.
    by: str


class DatagenRunStoppedData(DatagenRunControlData):
    # How it was stopped: finished by hand or cancelled.
    action: Literal["finish", "cancel"]


class DatagenRunPausedData(DatagenRunEventData):
    # Who paused it; None when the instance did, for `reason`.
    by: str | None
    reason: DatagenPauseReason | None


class DatagenRunProblemData(DatagenRunEventData):
    """A worker was Blocked from the run."""

    problem: Literal["worker_blocked"]
    worker: str
    reason: DatagenBlockReason


class WorkerEventData(Model):
    worker: WorkerRow
    # The worker's page.
    url: str


class WorkerDisabledData(WorkerEventData):
    by: str
    reason: str


class WorkerEnabledData(WorkerEventData):
    by: str


class WebhookTestData(Model):
    # The webhook's name, and the page of its settings.
    webhook: str
    url: str


class Envelope(Model):
    # The message ID, the same in every attempt and redelivery: deduplicate by it.
    id: uuid.UUID
    # When the event happened.
    timestamp: datetime
    instance_url: str


class TestCreatedEnvelope(Envelope):
    type: Literal["test.created"]
    data: TestEventData


class TestStartedEnvelope(Envelope):
    """Its first pair was reported."""

    type: Literal["test.started"]
    data: TestEventData


class TestFinishedEnvelope(Envelope):
    """It ended by itself: by its verdict or at its last pair."""

    type: Literal["test.finished"]
    data: TestFinishedData


class TestStoppedEnvelope(Envelope):
    """Someone finished it by hand or cancelled it."""

    type: Literal["test.stopped"]
    data: TestStoppedData


class TestPausedEnvelope(Envelope):
    type: Literal["test.paused"]
    data: TestControlData


class TestResumedEnvelope(Envelope):
    type: Literal["test.resumed"]
    data: TestControlData


class TestProblemEnvelope(Envelope):
    type: Literal["test.problem"]
    data: TestProblemData


class DatagenRunCreatedEnvelope(Envelope):
    type: Literal["datagen_run.created"]
    data: DatagenRunEventData


class DatagenRunStartedEnvelope(Envelope):
    """Its first Chunk was accepted."""

    type: Literal["datagen_run.started"]
    data: DatagenRunEventData


class DatagenRunFinishedEnvelope(Envelope):
    """It reached its target."""

    type: Literal["datagen_run.finished"]
    data: DatagenRunEventData


class DatagenRunStoppedEnvelope(Envelope):
    """Someone finished it short of its target or cancelled it."""

    type: Literal["datagen_run.stopped"]
    data: DatagenRunStoppedData


class DatagenRunPausedEnvelope(Envelope):
    """Someone paused it, or the instance did."""

    type: Literal["datagen_run.paused"]
    data: DatagenRunPausedData


class DatagenRunResumedEnvelope(Envelope):
    type: Literal["datagen_run.resumed"]
    data: DatagenRunControlData


class DatagenRunProblemEnvelope(Envelope):
    type: Literal["datagen_run.problem"]
    data: DatagenRunProblemData


class WorkerDisabledEnvelope(Envelope):
    type: Literal["worker.disabled"]
    data: WorkerDisabledData


class WorkerEnabledEnvelope(Envelope):
    type: Literal["worker.enabled"]
    data: WorkerEnabledData


class WorkerOfflineEnvelope(Envelope):
    """Not seen past the instance's inactive threshold."""

    type: Literal["worker.offline"]
    data: WorkerEventData


class WebhookTestEnvelope(Envelope):
    """Sent by Send test event."""

    type: Literal["webhook.test"]
    data: WebhookTestData
