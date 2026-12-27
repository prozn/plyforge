"""ORM models. They stay separate from the Pydantic API and protocol models."""

import enum
import uuid
from dataclasses import dataclass
from datetime import datetime

from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Sequence,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from plyforge import stats
from plyforge.fairness import WorkId, WorkKind
from plyforge_protocol import PairResults

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _stored_results(
    pentanomial: list[int] | None, wins: int | None, losses: int | None, draws: int | None
) -> PairResults | None:
    """Results kept in four columns, or None while they are unset."""
    if pentanomial is None or wins is None or losses is None or draws is None:
        return None
    return PairResults(pentanomial=list(pentanomial), wins=wins, losses=losses, draws=draws)


# The longest title a test may have.
TITLE_LENGTH = 120


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012  # SQLAlchemy's documented class-level mapping


class Role(enum.StrEnum):
    MEMBER = "member"
    APPROVER = "approver"
    ADMIN = "admin"


class TokenScope(enum.StrEnum):
    """What an API token may do: GET only, or all its member's current role allows."""

    READ = "read"
    WRITE = "write"


class UserStatus(enum.StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    DEACTIVATED = "deactivated"


def _enum(cls: type[enum.StrEnum], name: str) -> Enum:
    return Enum(cls, name=name, values_callable=lambda members: [m.value for m in members])


def _text_enum(cls: type[enum.StrEnum]) -> Enum:
    """A text column holding the enum's values, without a Postgres enum type, so values
    can be added without a migration."""
    return Enum(
        cls,
        native_enum=False,
        create_constraint=False,
        length=64,
        values_callable=lambda members: [m.value for m in members],
    )


class InstanceState(Base):
    """The single row of instance-wide secrets created on first start."""

    __tablename__ = "instance_state"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    session_secret: Mapped[bytes] = mapped_column(LargeBinary)
    # Keyed hash of the current one-time setup token; None once an admin exists.
    setup_token_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    # A new one at each restore of a backup, None before the first. Training data that grows
    # on after a restore may differ from what it grew into before.
    restore_id: Mapped[uuid.UUID | None]


class InstanceSettings(Base):
    """The single row of instance-wide settings, created on first start with defaults."""

    __tablename__ = "instance_settings"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    # How long a Batch should take to play.
    batch_minutes: Mapped[int] = mapped_column(default=15, server_default=text("15"))
    # A worker whose NPS factor (Reference NPS over its bench speed) is above this is
    # too slow to play a test at its time control, and is refused that test.
    max_nps_factor: Mapped[float] = mapped_column(Float, default=3.0, server_default=text("3.0"))
    # A worker not seen for this long is offline: it isn't counted as connected and
    # moves to the Offline section of the Workers table.
    inactive_minutes: Mapped[int] = mapped_column(default=5, server_default=text("5"))
    # Whether people may register without an Invite. Their accounts wait, pending, for
    # an admin's approval.
    open_registration: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    public_view: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    allow_search_engines: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    # Whether people may join and sign in with GitHub, through the OAuth app below.
    github_sign_in: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    github_client_id: Mapped[str | None] = mapped_column(String(255))
    # Write-only through the API.
    github_client_secret: Mapped[str | None] = mapped_column(String(255))
    # The largest a Book's plain text may be, in MB (MiB).
    max_book_mb: Mapped[int] = mapped_column(default=512, server_default=text("512"))
    # The largest a Network may be, in MB (MiB), as it was uploaded.
    max_network_mb: Mapped[int] = mapped_column(default=512, server_default=text("512"))
    # PGN retention, both off when None: delete a closed test's PGNs this many days
    # after it finished, and keep all PGNs within this many MB (MiB) by deleting the
    # oldest closed tests' first.
    pgn_retention_days: Mapped[int | None]
    pgn_max_mb: Mapped[int | None]
    # Training data retention, as for PGNs: the days an ended Datagen run's is kept, and
    # the MB (MiB) that all of it is kept within by deleting the oldest ended runs' first.
    training_data_retention_days: Mapped[int | None]
    training_data_max_mb: Mapped[int | None]
    # The MB (MiB) of Training data at which Datagen runs are paused. A start sets it from
    # the disk's free space if it isn't set yet, which 0 stands for.
    training_data_cap_mb: Mapped[int] = mapped_column(default=0, server_default=text("0"))


# The name NAMING_CONVENTION gives the unique constraint on `User.github_id`.
GITHUB_ID_UNIQUE = "uq_users_github_id"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("uq_users_username_lower", text("lower(username)"), unique=True),
        # An account keeps at least one way to sign in.
        CheckConstraint(
            "password_hash IS NOT NULL OR github_id IS NOT NULL", name="sign_in_method"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(39))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    # The linked GitHub identity: its numeric ID, which never changes, and its login as
    # of the last sign-in. One GitHub identity links to one account.
    github_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    github_login: Mapped[str | None] = mapped_column(String(39))
    role: Mapped[Role] = mapped_column(_enum(Role, "role"))
    status: Mapped[UserStatus] = mapped_column(_enum(UserStatus, "user_status"))
    # Whether an admin granted it the datagen permission. Approvers and admins have the
    # permission without it: see `permissions.may_generate_data`.
    datagen_permission: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_at: Mapped[datetime]


class Session(Base):
    """A browser sign-in. Only a keyed hash of the cookie value is stored."""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]


class Invite(Base):
    """A single-use link an admin made for one person to join with a role. Only a keyed
    hash of its token is stored. Revoking it deletes it; using it records who did."""

    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    role: Mapped[Role] = mapped_column(_enum(Role, "role"))
    # Whether whoever joins by it is granted the datagen permission.
    datagen_permission: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    used_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id], lazy="selectin")


class PasswordReset(Base):
    """A one-time link an admin made for an account to set a new password. Only a keyed
    hash of its token is stored. Using it deletes it."""

    __tablename__ = "password_resets"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]


class Engine(Base):
    """A registered git repo. Its Revisions resolve against a bare mirror on `/data`.

    Engines are archived, never deleted: old tests keep pointing at them."""

    __tablename__ = "engines"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    repo_url: Mapped[str] = mapped_column(String(2048))
    default_base_ref: Mapped[str] = mapped_column(String(255))
    # The speed time controls are scaled to, unless a Build profile sets its own.
    reference_nps: Mapped[int] = mapped_column(server_default=text("1000000"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]
    archived_at: Mapped[datetime | None]
    # The read credential of a private repo, which the instance fetches with and sends
    # to workers with their Batches. The API never returns it.
    credential: Mapped[str | None] = mapped_column(Text)
    credential_set_at: Mapped[datetime | None]
    # The repo URL the credential was set for. It is only ever sent to that URL's
    # scheme, host and port, even if the repo moves while it is being set.
    credential_repo_url: Mapped[str | None] = mapped_column(String(2048))
    # How workers run its own datagen, and the arguments that fill the template's
    # `{extra}` unless a run gives its own (`plyforge_protocol.datagen`). None takes no
    # Datagen runs.
    datagen_command: Mapped[str | None] = mapped_column(Text)
    datagen_extra_args: Mapped[str] = mapped_column(Text, server_default="")

    build_profiles: Mapped[list[BuildProfile]] = relationship(
        order_by="BuildProfile.id", lazy="selectin", cascade="all, delete-orphan"
    )
    created_by: Mapped[User] = relationship(lazy="selectin")
    # In the order they became Owners: whoever registered it first.
    ownerships: Mapped[list[EngineOwner]] = relationship(
        order_by="EngineOwner.id", lazy="selectin", cascade="all, delete-orphan"
    )
    forks: Mapped[list[EngineFork]] = relationship(
        order_by="EngineFork.id", lazy="selectin", cascade="all, delete-orphan"
    )
    # Its defaults for each test type it has any for.
    defaults: Mapped[list[EngineDefaults]] = relationship(
        lazy="selectin", cascade="all, delete-orphan"
    )
    presets: Mapped[list[Preset]] = relationship(
        order_by="Preset.name", lazy="selectin", cascade="all, delete-orphan"
    )

    @property
    def owners(self) -> list[User]:
        """The members who may edit it, in the order they became Owners."""
        return [ownership.user for ownership in self.ownerships]

    @property
    def owner_ids(self) -> frozenset[int]:
        return frozenset(ownership.user_id for ownership in self.ownerships)

    def fork_of(self, user_id: int) -> EngineFork | None:
        return next((fork for fork in self.forks if fork.user_id == user_id), None)

    @property
    def profile_names(self) -> frozenset[str]:
        return frozenset(profile.name for profile in self.build_profiles)

    @property
    def datagen_build_profile(self) -> BuildProfile | None:
        """The Build profile chosen for its Datagen runs; None leaves them its default one."""
        return next((p for p in self.build_profiles if p.is_datagen_default), None)

    def defaults_for(self, test_type: TestType) -> EngineDefaults | None:
        return next((row for row in self.defaults if row.type == test_type), None)

    def preset_named(self, name: str) -> Preset | None:
        return next((preset for preset in self.presets if preset.name == name), None)


class EngineSlug(Base):
    """A slug an Engine was renamed from, which still leads to it."""

    __tablename__ = "engine_slugs"

    slug: Mapped[str] = mapped_column(String(64), primary_key=True)
    engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id", ondelete="CASCADE"), index=True)


class EngineOwner(Base):
    """A member who may edit an Engine."""

    __tablename__ = "engine_owners"
    __table_args__ = (UniqueConstraint("engine_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))

    user: Mapped[User] = relationship(lazy="selectin")


class EngineFork(Base):
    """A member's fork of an Engine's repo, which their Dev Revisions come from."""

    __tablename__ = "engine_forks"
    __table_args__ = (UniqueConstraint("engine_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(String(2048))

    user: Mapped[User] = relationship(lazy="selectin")


# A Build profile accepts gcc, then clang, unless it says otherwise.
DEFAULT_COMPILERS_SQL = (
    """'[{"compiler": "gcc", "min_version": null}, {"compiler": "clang", "min_version": null}]'"""
    "::jsonb"
)


class BuildProfile(Base):
    """One way of compiling an Engine."""

    __tablename__ = "build_profiles"
    __table_args__ = (
        UniqueConstraint("engine_id", "name"),
        Index(
            "uq_build_profiles_one_default",
            "engine_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
        Index(
            "uq_build_profiles_one_datagen_default",
            "engine_id",
            unique=True,
            postgresql_where=text("is_datagen_default"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64))
    is_default: Mapped[bool]
    # Whether its Engine's Datagen runs build it unless they say otherwise.
    is_datagen_default: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    # Where `make` runs, relative to the repository root.
    build_dir: Mapped[str] = mapped_column(String(255))
    # The make targets it builds, in order, such as `profile-build`; empty builds make's
    # default target.
    make_targets: Mapped[list[str]] = mapped_column(ARRAY(String(64)), server_default="{}")
    # The `NAME=value` make variables it sets, such as `TUNE=1`.
    make_variables: Mapped[list[str]] = mapped_column(ARRAY(String(256)), server_default="{}")
    # The `make` variable a worker sets to the Network's path; None for an engine that
    # bundles or downloads its own network. No server default, so that None is stored
    # as given: the API defaults it to `EVALFILE`.
    network_make_variable: Mapped[str | None] = mapped_column(String(64))
    # The speed time controls are scaled to; None uses the Engine's.
    reference_nps: Mapped[int | None]
    # Whether a test needs each side's bench up front, typed or read from the commit's
    # `Bench:` line. Off, the first bench a worker reports becomes the expected one.
    check_bench: Mapped[bool] = mapped_column(server_default=text("true"))
    # The compilers it builds with, in order of preference, as protocol
    # `AcceptedCompiler`s: `{"compiler": "clang", "min_version": "15"}`.
    compilers: Mapped[list[dict[str, str | None]]] = mapped_column(
        JSONB, server_default=text(DEFAULT_COMPILERS_SQL)
    )
    # CPU flags a worker must have, from the protocol's list; none by default.
    cpu_flags: Mapped[list[str]] = mapped_column(ARRAY(String(32)), server_default="{}")
    # The operating systems a worker may run; empty allows any.
    oses: Mapped[list[str]] = mapped_column(ARRAY(String(16)), server_default="{}")

    def resolved_reference_nps(self, engine: Engine) -> int:
        return engine.reference_nps if self.reference_nps is None else self.reference_nps


class BookVariant(enum.StrEnum):
    STANDARD = "standard"
    FRC = "frc"


class BookFormat(enum.StrEnum):
    """How fastchess reads a Book: one position per line, or one game per opening."""

    EPD = "epd"
    PGN = "pgn"


class BookState(enum.StrEnum):
    """Whether tests may choose a Book: live while its file is here; missing when its
    file went from the disk but nobody deleted it, which adding it again mends; deleted
    when someone deleted it, which removes the file and keeps the row."""

    LIVE = "live"
    MISSING = "missing"
    DELETED = "deleted"


# The name of the unique index on a Book's name, in any case.
BOOK_NAME_UNIQUE = "uq_books_name_lower"


class Book(Base):
    """An instance-wide set of openings, identified by the SHA-256 of its plain text,
    which the instance keeps under `/data/books`."""

    __tablename__ = "books"
    __table_args__ = (
        Index(BOOK_NAME_UNIQUE, text("lower(name)"), unique=True),
        CheckConstraint("plies IS NULL OR (format = 'pgn' AND plies > 0)", name="plies"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    variant: Mapped[BookVariant] = mapped_column(_enum(BookVariant, "book_variant"))
    format: Mapped[BookFormat] = mapped_column(_enum(BookFormat, "book_format"))
    # Openings it holds: EPD lines or PGN games.
    positions: Mapped[int]
    # Bytes of plain text.
    size: Mapped[int] = mapped_column(BigInteger)
    # How many plies of each PGN game to play before the engines take over; None for
    # all of them, and always None for EPD.
    plies: Mapped[int | None]
    # Where it was imported from, or the name of the file uploaded.
    filename: Mapped[str | None] = mapped_column(String(255))
    added_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    added_at: Mapped[datetime]
    # Who deleted it and when; None while it isn't deleted.
    deleted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None]

    added_by: Mapped[User] = relationship(foreign_keys=[added_by_id], lazy="selectin")
    deleted_by: Mapped[User | None] = relationship(foreign_keys=[deleted_by_id], lazy="selectin")


class NetworkState(enum.StrEnum):
    """Whether tests may choose a Network: live while its file is here; missing when its
    file went from the disk but nobody deleted it, which uploading it again mends;
    deleted when someone deleted it, which keeps the row."""

    LIVE = "live"
    MISSING = "missing"
    DELETED = "deleted"


# The name of the unique index on a Network's name within its Engine, in any case.
NETWORK_NAME_UNIQUE = "uq_networks_engine_id_name_lower"
# The name of the unique constraint on a Network's hash within its Engine.
NETWORK_SHA256_UNIQUE = "uq_networks_engine_id_sha256"
# The name of the partial unique index that lets an Engine have one default Network.
NETWORK_ONE_DEFAULT = "uq_networks_one_default"


class Network(Base):
    """An Engine's weights file, identified by the SHA-256 of the file as uploaded, which
    the instance keeps under `/data/networks`. Rows are per Engine and files per hash, so
    one file may back Networks of several Engines."""

    __tablename__ = "networks"
    __table_args__ = (
        Index(NETWORK_NAME_UNIQUE, "engine_id", text("lower(name)"), unique=True),
        UniqueConstraint("engine_id", "sha256", name=NETWORK_SHA256_UNIQUE),
        Index(NETWORK_ONE_DEFAULT, "engine_id", unique=True, postgresql_where=text("is_default")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id"))
    sha256: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(64))
    # Whether it is its Engine's default, which each side of a new test uses unless
    # something else picks a Network. Only a live Network becomes the default.
    is_default: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    # Bytes, as uploaded.
    size: Mapped[int] = mapped_column(BigInteger)
    # The name of the file uploaded.
    filename: Mapped[str | None] = mapped_column(String(255))
    added_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    added_at: Mapped[datetime]
    # Who deleted it and when; None while it isn't deleted.
    deleted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None]

    added_by: Mapped[User] = relationship(foreign_keys=[added_by_id], lazy="selectin")
    deleted_by: Mapped[User | None] = relationship(foreign_keys=[deleted_by_id], lazy="selectin")


class TestType(enum.StrEnum):
    """A test's type."""

    FIXED_GAMES = "fixed_games"
    SPRT = "sprt"
    SPSA = "spsa"


class ScaleMethod(enum.StrEnum):
    """Whose bench speed scales a test's time control: Base's, Dev's, or the mean of the
    two factors."""

    BASE = "base"
    DEV = "dev"
    MEAN = "mean"


class InstanceDefaults(Base):
    """The instance's test defaults for one test type: a `defaults.InstanceDefaults`,
    which gives every setting of the type."""

    __tablename__ = "instance_defaults"

    type: Mapped[TestType] = mapped_column(_enum(TestType, "test_type"), primary_key=True)
    settings: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class EngineDefaults(Base):
    """An Engine's test defaults for one test type: a sparse `defaults.SidedSettings`."""

    __tablename__ = "engine_defaults"

    engine_id: Mapped[int] = mapped_column(
        ForeignKey("engines.id", ondelete="CASCADE"), primary_key=True
    )
    type: Mapped[TestType] = mapped_column(_enum(TestType, "test_type"), primary_key=True)
    settings: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class Preset(Base):
    """A named set of test defaults on an Engine, applied on top of its defaults: a
    sparse `defaults.PresetSettings`."""

    __tablename__ = "presets"
    __table_args__ = (UniqueConstraint("engine_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64))
    settings: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class TestState(enum.StrEnum):
    """Where a test is in its life. Pending and running tests take new Batches; a paused
    one waits to be resumed. Finished and cancelled tests are closed: they take no more
    Batches, though reports already in flight still count."""

    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    FINISHED = "finished"
    CANCELLED = "cancelled"


# The states in which a test takes new Batches.
OPEN_STATES = frozenset({TestState.PENDING, TestState.RUNNING})
# The states of a test that may still take Batches, and so still needs its Book's and
# Networks' files.
LIVE_STATES = frozenset({TestState.PENDING, TestState.RUNNING, TestState.PAUSED})
# The states in which a test has ended, by a verdict, its last pair or someone's action.
CLOSED_STATES = frozenset({TestState.FINISHED, TestState.CANCELLED})


class TestAction(enum.StrEnum):
    """What someone may do to a test from its page, if its state allows it and they may
    control the test. `edit` changes its priority or throughput."""

    PAUSE = "pause"
    RESUME = "resume"
    EDIT = "edit"
    FINISH = "finish"
    CANCEL = "cancel"
    DELETE = "delete"


# The actions each state allows, in the order the test page shows them. A live test
# may be stopped and edited; an ended one only deleted.
_LIVE_ACTIONS = (TestAction.EDIT, TestAction.FINISH, TestAction.CANCEL, TestAction.DELETE)
ACTIONS: dict[TestState, tuple[TestAction, ...]] = {
    TestState.PENDING: (TestAction.PAUSE, *_LIVE_ACTIONS),
    TestState.RUNNING: (TestAction.PAUSE, *_LIVE_ACTIONS),
    TestState.PAUSED: (TestAction.RESUME, *_LIVE_ACTIONS),
    TestState.FINISHED: (TestAction.DELETE,),
    TestState.CANCELLED: (TestAction.DELETE,),
}


def states_allowing(action: TestAction) -> frozenset[TestState]:
    return frozenset(state for state, actions in ACTIONS.items() if action in actions)


class DatagenAction(enum.StrEnum):
    """What someone may do to a Datagen run from its page, as `TestAction` for a test.
    `edit` changes its target and extra arguments too."""

    PAUSE = "pause"
    RESUME = "resume"
    EDIT = "edit"
    FINISH = "finish"
    CANCEL = "cancel"
    DELETE_TRAINING_DATA = "delete_training_data"


# The actions each state allows a run, in the order its page shows them: a test's, but that
# it is never deleted. Once it has ended, its Training data may be.
DATAGEN_ACTIONS: dict[TestState, tuple[DatagenAction, ...]] = {
    state: (DatagenAction.DELETE_TRAINING_DATA,)
    if state in CLOSED_STATES
    else tuple(DatagenAction(action.value) for action in actions if action != TestAction.DELETE)
    for state, actions in ACTIONS.items()
}


def states_allowing_datagen(action: DatagenAction) -> frozenset[TestState]:
    return frozenset(state for state, actions in DATAGEN_ACTIONS.items() if action in actions)


class Verdict(enum.StrEnum):
    """How an SPRT ended: its LLR crossed the upper bound (passed) or the lower (failed)."""

    PASSED = "passed"
    FAILED = "failed"


class Test(Base):
    """A test. Each side records the typed Revision and the commit it pinned.

    An SPRT test also holds its hypotheses and, once its LLR crosses a bound, its
    verdict and the totals it was reached on. Pairs reported after that are kept in
    their Batches but left out of the results.
    """

    __tablename__ = "tests"
    __table_args__ = (
        CheckConstraint("throughput > 0", name="throughput_positive"),
        # The test list's type filter, newest first.
        Index("ix_tests_type_id", "type", "id"),
        # Each side's Network is one of its own Engine's.
        ForeignKeyConstraint(
            ["dev_engine_id", "dev_network_sha256"],
            ["networks.engine_id", "networks.sha256"],
            name="fk_tests_dev_network_networks",
        ),
        ForeignKeyConstraint(
            ["base_engine_id", "base_network_sha256"],
            ["networks.engine_id", "networks.sha256"],
            name="fk_tests_base_network_networks",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[TestType] = mapped_column(_enum(TestType, "test_type"))
    state: Mapped[TestState] = mapped_column(_enum(TestState, "test_state"))
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    # The author's own words, outside the defaults stack; empty if they gave none.
    title: Mapped[str] = mapped_column(String(TITLE_LENGTH), server_default="")
    description: Mapped[str] = mapped_column(Text, server_default="")

    dev_engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id"))
    dev_profile_id: Mapped[int] = mapped_column(ForeignKey("build_profiles.id"))
    # Each side's Build profile by its name at creation, the effective value of its
    # `profile` setting, which a later rename of the profile leaves as it was.
    dev_profile_name: Mapped[str] = mapped_column(String(64))
    base_profile_name: Mapped[str] = mapped_column(String(64))
    dev_ref: Mapped[str] = mapped_column(String(255))
    dev_sha: Mapped[str] = mapped_column(String(40))
    base_engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id"))
    base_profile_id: Mapped[int] = mapped_column(ForeignKey("build_profiles.id"))
    base_ref: Mapped[str] = mapped_column(String(255))
    base_sha: Mapped[str] = mapped_column(String(40))
    # Snapshots taken when the test was created, so later edits to the Engine or its
    # Build profiles never change how a test builds: where each side's commit is
    # fetched from (the author's fork or the Engine's repo), and how it builds, as a
    # `BuildSnapshot`.
    dev_repo_url: Mapped[str] = mapped_column(String(2048))
    base_repo_url: Mapped[str] = mapped_column(String(2048))
    dev_build: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    base_build: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    # The node count each side's `bench` must give. None until the first worker reports
    # one, for a side whose Build profile doesn't check the bench against the commit.
    dev_bench: Mapped[int | None]
    base_bench: Mapped[int | None]
    # Whether the author typed each side's bench, rather than it coming from the commit
    # or the first worker's report. A clone keeps a typed one only for the same commit.
    dev_bench_typed: Mapped[bool] = mapped_column(server_default=text("false"))
    base_bench_typed: Mapped[bool] = mapped_column(server_default=text("false"))
    # Each side's engine's `Threads` UCI option, so the threads one game takes.
    dev_threads: Mapped[int] = mapped_column(server_default=text("1"))
    base_threads: Mapped[int] = mapped_column(server_default=text("1"))
    dev_hash: Mapped[int | None]
    base_hash: Mapped[int | None]
    dev_options: Mapped[str] = mapped_column(default="", server_default="")
    base_options: Mapped[str] = mapped_column(default="", server_default="")
    # The pieces of Syzygy tables a worker needs to play the test; None for none.
    syzygy: Mapped[int | None]
    # Resignation and evaluation-based draw adjudication, as JSON dicts matching
    # `ResignAdjudication` / `DrawAdjudication`; None when disabled.
    resign: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    draw: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # The Book its games open from, as a `books.BookSnapshot` taken at creation; None
    # for no Book, as for every test created before Books.
    book: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB)
    # Each side's Network of its Engine, by the hash it had at creation; None for none,
    # as for every test created before Networks.
    dev_network_sha256: Mapped[str | None] = mapped_column(String(64))
    base_network_sha256: Mapped[str | None] = mapped_column(String(64))
    # Whether its workers upload the games they play, and when retention deleted them;
    # None while they are kept.
    save_pgns: Mapped[bool] = mapped_column(server_default=text("false"))
    pgns_deleted_at: Mapped[datetime | None]

    # Scheduling: a worker is offered only the highest priority it may play, and the
    # tests of that priority share the threads of their workers by throughput.
    priority: Mapped[int] = mapped_column(server_default=text("0"))
    throughput: Mapped[int] = mapped_column(server_default=text("100"))

    # The time control at Reference NPS, which each worker's NPS factor scales.
    tc: Mapped[str] = mapped_column(String(64))
    # Every pair a Fixed-games test plays; the most an SPRT test may play, if it has
    # a maximum.
    pairs: Mapped[int | None]
    # Shuffles the Book: pair n plays position n of the shuffled order, wrapping.
    opening_seed: Mapped[int]
    # Snapshotted from the Dev Build profile, or its Engine, when the test is created.
    reference_nps: Mapped[int] = mapped_column(server_default=text("1000000"))
    scale_method: Mapped[ScaleMethod] = mapped_column(
        _enum(ScaleMethod, "scale_method"), server_default=ScaleMethod.BASE.value
    )

    # The defaults stack as it resolved at creation: the layer that gave each setting,
    # by path (`tc`, `dev.threads`), as a `defaults.Source`; the author's Overrides as
    # given, a `defaults.SidedSettings`, even those equal to the default; and the Preset
    # chosen, by its name then. Empty for tests created before the stack.
    setting_sources: Mapped[dict[str, str]] = mapped_column(JSONB, server_default="{}")
    # Each setting's value as the stack resolved it at creation, by path as its draft
    # gives them (`threads` for an SPSA test's one configuration), for its clones to
    # compare with. Never changes after: an edited priority keeps its creation value.
    setting_values: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, server_default="{}")
    overrides: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, server_default="{}")
    preset: Mapped[str | None] = mapped_column(String(64))

    # SPRT only: H0 Elo = elo0, H1 Elo = elo1 in `elo_model`, and the error rates.
    elo0: Mapped[float | None] = mapped_column(Float)
    elo1: Mapped[float | None] = mapped_column(Float)
    elo_model: Mapped[stats.EloModel | None] = mapped_column(_enum(stats.EloModel, "elo_model"))
    alpha: Mapped[float | None] = mapped_column(Float)
    beta: Mapped[float | None] = mapped_column(Float)
    # SPRT only, once its LLR crossed a bound: the verdict and the totals it froze.
    verdict: Mapped[Verdict | None] = mapped_column(_enum(Verdict, "verdict"))
    verdict_pentanomial: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    verdict_wins: Mapped[int | None] = mapped_column(BigInteger)
    verdict_losses: Mapped[int | None] = mapped_column(BigInteger)
    verdict_draws: Mapped[int | None] = mapped_column(BigInteger)
    verdict_endings: Mapped[dict[str, int] | None] = mapped_column(JSONB)
    # Running totals over every Batch's latest report, so reading a test never reads its
    # Batches (ADR 0009). `count_report` keeps them, under the test's lock. A test with no
    # maximum may play more games than a 32-bit integer holds, though not more pairs.
    reported_pentanomial: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), server_default="{0,0,0,0,0}"
    )
    reported_wins: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    reported_losses: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    reported_draws: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    reported_endings: Mapped[dict[str, int]] = mapped_column(JSONB, server_default="{}")
    # Whether any worker has built its engines.
    built: Mapped[bool] = mapped_column(server_default=text("false"))
    # Every pair below this one is finished, so an offer looks for free pairs only among
    # the Batches that reach past it. It may lag behind: an offer moves it up.
    pairs_settled: Mapped[int] = mapped_column(server_default=text("0"))
    # The newest history point, whose statistics are those of the results. Set with
    # each point; None before the first pair finishes. The FK closes a cycle with
    # results_points, so it is added once both tables exist.
    latest_point_id: Mapped[int | None] = mapped_column(
        ForeignKey("results_points.id", ondelete="SET NULL", use_alter=True)
    )

    dev_engine: Mapped[Engine] = relationship(foreign_keys=[dev_engine_id], lazy="selectin")
    dev_profile: Mapped[BuildProfile] = relationship(foreign_keys=[dev_profile_id], lazy="selectin")
    base_engine: Mapped[Engine] = relationship(foreign_keys=[base_engine_id], lazy="selectin")
    base_profile: Mapped[BuildProfile] = relationship(
        foreign_keys=[base_profile_id], lazy="selectin"
    )
    dev_network: Mapped[Network | None] = relationship(
        primaryjoin="and_(Network.engine_id == Test.dev_engine_id, "
        "Network.sha256 == Test.dev_network_sha256)",
        viewonly=True,
        lazy="selectin",
    )
    base_network: Mapped[Network | None] = relationship(
        primaryjoin="and_(Network.engine_id == Test.base_engine_id, "
        "Network.sha256 == Test.base_network_sha256)",
        viewonly=True,
        lazy="selectin",
    )
    # Its Batches and their PGN files have no relationship here on purpose: a long test has
    # thousands, so read the totals above, or query the few that are needed (ADR 0009).
    blocks: Mapped[list[TestBlock]] = relationship(lazy="selectin")
    latest_point: Mapped[ResultsPoint | None] = relationship(
        foreign_keys=[latest_point_id], lazy="selectin", post_update=True
    )
    # An SPSA test's parameters, schedule and current values; None for other types.
    spsa: Mapped[SpsaState | None] = relationship(lazy="selectin")

    @property
    def work(self) -> WorkId:
        """The test, as the fairness rule knows it."""
        return WorkId(WorkKind.TEST, self.id)

    @property
    def game_threads(self) -> int:
        """The CPU threads one of its games takes: the more of its two sides'."""
        return max(self.dev_threads, self.base_threads)

    @property
    def sprt(self) -> stats.Sprt | None:
        """An SPRT test's hypotheses and error rates; None for other types."""
        if (
            self.elo0 is None
            or self.elo1 is None
            or self.elo_model is None
            or self.alpha is None
            or self.beta is None
        ):
            return None
        return stats.Sprt(self.elo0, self.elo1, self.elo_model, self.alpha, self.beta)

    @property
    def verdict_results(self) -> PairResults | None:
        """The results an SPRT's verdict was reached on; None until it has one."""
        return _stored_results(
            self.verdict_pentanomial, self.verdict_wins, self.verdict_losses, self.verdict_draws
        )

    @verdict_results.setter
    def verdict_results(self, results: PairResults) -> None:
        self.verdict_pentanomial = list(results.pentanomial)
        self.verdict_wins, self.verdict_losses = results.wins, results.losses
        self.verdict_draws = results.draws

    @property
    def results(self) -> PairResults:
        """The finished pairs counted in the results: every Batch's, or those an SPRT's
        verdict was reached on."""
        verdict = self.verdict_results
        return self.reported_results if verdict is None else verdict

    @property
    def reported_results(self) -> PairResults:
        """The finished pairs of every Batch, including any after an SPRT's verdict."""
        return PairResults(
            pentanomial=list(self.reported_pentanomial),
            wins=self.reported_wins,
            losses=self.reported_losses,
            draws=self.reported_draws,
        )

    def count_report(self, batch: Batch, results: PairResults, endings: dict[str, int]) -> None:
        """Store the Batch's latest cumulative report, and count it in the test's totals in
        place of the Batch's last one. The caller holds the test's lock."""
        last = batch.results
        self.reported_pentanomial = [
            total - old + new
            for total, old, new in zip(
                self.reported_pentanomial, last.pentanomial, results.pentanomial, strict=True
            )
        ]
        self.reported_wins += results.wins - last.wins
        self.reported_losses += results.losses - last.losses
        self.reported_draws += results.draws - last.draws
        self.reported_endings = {
            ending: self.reported_endings.get(ending, 0)
            - batch.endings.get(ending, 0)
            + endings.get(ending, 0)
            for ending in self.reported_endings.keys() | endings.keys()
        }
        batch.results = results
        batch.endings = endings

    @property
    def build_failing(self) -> bool:
        """Whether some worker is Blocked by a failed build and no worker has built the
        engines."""
        failed = any(block.reason == BlockReason.BUILD_FAILED for block in self.blocks)
        return failed and not self.built

    @property
    def endings(self) -> dict[str, int]:
        """How the games counted in the results ended, by fastchess termination."""
        return dict(self.reported_endings if self.verdict_endings is None else self.verdict_endings)


class ResultsPoint(Base):
    """A test's totals after a report that finished new pairs, for its history charts.

    Its statistics are worked out once, from `pentanomial`, when the point is added, so
    reading a long history costs no maths (ADR 0003). If a formula changes, a migration
    works them out again from the counts.
    """

    __tablename__ = "results_points"

    id: Mapped[int] = mapped_column(primary_key=True)
    test_id: Mapped[int] = mapped_column(ForeignKey("tests.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime]
    # The test's pentanomial over every finished pair at that moment.
    pentanomial: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    # Logistic Elo under a normal approximation, its 95% half-width and the likelihood
    # of superiority; normalised Elo and its 95% half-width.
    elo: Mapped[float] = mapped_column(Float)
    elo_error: Mapped[float] = mapped_column(Float)
    los: Mapped[float] = mapped_column(Float)
    nelo: Mapped[float] = mapped_column(Float)
    nelo_error: Mapped[float] = mapped_column(Float)
    # SPRT only: the LLR, and the median-unbiased logistic Elo with its 95% interval
    # and likelihood of superiority.
    llr: Mapped[float | None] = mapped_column(Float)
    sprt_elo: Mapped[float | None] = mapped_column(Float)
    sprt_elo_low: Mapped[float | None] = mapped_column(Float)
    sprt_elo_high: Mapped[float | None] = mapped_column(Float)
    sprt_los: Mapped[float | None] = mapped_column(Float)


class WorkerToken(Base):
    """A secret a member's workers connect with. Only a keyed hash is stored."""

    __tablename__ = "worker_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    label: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    # Set when it stops connecting workers, as when its member is deactivated. Kept,
    # since its workers point to it.
    revoked_at: Mapped[datetime | None]


class ApiToken(Base):
    """A secret a member scripts the instance with on `/api/v1`. Only a keyed hash is
    stored."""

    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    label: Mapped[str] = mapped_column(String(100))
    scope: Mapped[TokenScope] = mapped_column(_enum(TokenScope, "token_scope"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime]
    # None for a token that never expires.
    expires_at: Mapped[datetime | None]
    last_used_at: Mapped[datetime | None]
    # Set when its member or an admin revokes it, or its member is deactivated.
    revoked_at: Mapped[datetime | None]


class DisableLevel(enum.StrEnum):
    """Who disabled a worker, and so who may re-enable it."""

    # Its owner, who may re-enable it.
    OWNER = "owner"
    # An approver, whom only an approver may overrule.
    APPROVER = "approver"


class Worker(Base):
    """A machine, identified by the UUID it created on its first run."""

    __tablename__ = "workers"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    token_id: Mapped[int] = mapped_column(ForeignKey("worker_tokens.id"))
    version: Mapped[str] = mapped_column(String(64))
    # The worker protocol version of its latest call: the instance's, unless the call
    # was refused with `upgrade-required`.
    protocol_version: Mapped[int]
    capabilities: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    # The nodes per second of the latest bench on each game slot, in slot order: the mean
    # of Dev's and Base's. Each Lane benches its own slots. None until it benches, and
    # again when a restart changes its slots.
    slot_nps: Mapped[list[float] | None] = mapped_column(ARRAY(Float))
    # Whether webhooks were told it went offline since it was last seen. Every call it
    # makes clears it.
    offline_announced: Mapped[bool] = mapped_column(default=False)

    # Set while it is disabled: it gets no work until the level that disabled it
    # re-enables it. All four are set together, or none.
    disabled_at: Mapped[datetime | None]
    disabled_reason: Mapped[str | None] = mapped_column(String(500))
    disabled_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    disabled_level: Mapped[DisableLevel | None] = mapped_column(
        _enum(DisableLevel, "disable_level")
    )

    # The Engines an admin pinned it to, whose tests alone it plays; empty for any.
    pinned_engines: Mapped[list[Engine]] = relationship(
        secondary="worker_engine_pins", order_by="Engine.slug", lazy="selectin"
    )


class WorkerEnginePin(Base):
    """An Engine an admin pinned a worker to."""

    __tablename__ = "worker_engine_pins"

    worker_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workers.id", ondelete="CASCADE"), primary_key=True
    )
    engine_id: Mapped[int] = mapped_column(
        ForeignKey("engines.id", ondelete="CASCADE"), primary_key=True
    )


class BatchEnd(enum.StrEnum):
    """Why the instance ended a Batch before its lease ran out."""

    # Its worker was Blocked from its test.
    BLOCKED = "blocked"
    # Its test was paused or closed.
    STOPPED = "stopped"


class Batch(Base):
    """Pairs leased to one Lane of a worker, with the latest cumulative report it sent."""

    __tablename__ = "batches"
    __table_args__ = (
        # The Batches that reach past a test's settled pairs, for offers.
        Index("ix_batches_test_id_pair_stop", "test_id", text("(pair_start + pair_count)")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    test_id: Mapped[int] = mapped_column(ForeignKey("tests.id", ondelete="CASCADE"), index=True)
    worker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workers.id"), index=True)
    pair_start: Mapped[int]
    pair_count: Mapped[int]
    concurrency: Mapped[int]
    # Its Lane: the CPU threads it takes, idle ones included, and which CPUs they are;
    # None for a worker that can't pin.
    lane_threads: Mapped[int]
    lane_cpus: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    # Its worker left it for a newer Batch on its Lane, as after a restart, so it isn't
    # being played, even while its lease is live.
    superseded: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime]
    lease_expires_at: Mapped[datetime]
    # When its latest report arrived; None until the first.
    reported_at: Mapped[datetime | None]
    # The latest report, from Dev's point of view and counting finished pairs only.
    # `finished` holds their pair numbers as ranges, such as `0-41,43,45`.
    finished: Mapped[str] = mapped_column(Text, server_default="")
    pentanomial: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    wins: Mapped[int] = mapped_column(default=0)
    losses: Mapped[int] = mapped_column(default=0)
    draws: Mapped[int] = mapped_column(default=0)
    endings: Mapped[dict[str, int]] = mapped_column(JSONB)
    # Reference NPS over the worker's bench speed at the start of the Batch, which
    # scales its time control; None until the worker reports its bench.
    nps_factor: Mapped[float | None] = mapped_column(Float)
    # The compilers its worker built Dev and Base with, such as `gcc 15.2.0`; None until
    # it reports its bench.
    dev_compiler: Mapped[str | None] = mapped_column(String(64))
    base_compiler: Mapped[str | None] = mapped_column(String(64))
    # Its worker built both engines: it benched them, even if a bench failed.
    built: Mapped[bool] = mapped_column(server_default=text("false"))
    # Why the instance ended it early; None while it plays, and when every pair finished
    # or its lease ran out.
    ended: Mapped[BatchEnd | None] = mapped_column(_enum(BatchEnd, "batch_end"))
    # Left out of its worker's time-loss count, games and time forfeits alike: the
    # worker restarted or was retried on the test since.
    time_loss_count_reset: Mapped[bool] = mapped_column(server_default=text("false"))

    # An SPSA test's Perturbations, which tile its pairs in order and are drawn one by one.
    perturbations: Mapped[list[Perturbation]] = relationship(
        order_by="Perturbation.pair_start", lazy="selectin"
    )

    @property
    def work(self) -> WorkId:
        """What it was leased from, as the fairness rule knows it."""
        return WorkId(WorkKind.TEST, self.test_id)

    @property
    def results(self) -> PairResults:
        """The finished pairs of its latest report."""
        return PairResults(
            pentanomial=list(self.pentanomial), wins=self.wins, losses=self.losses, draws=self.draws
        )

    @results.setter
    def results(self, results: PairResults) -> None:
        self.pentanomial = list(results.pentanomial)
        self.wins, self.losses, self.draws = results.wins, results.losses, results.draws


class PgnFile(Base):
    """The gzip PGN a worker uploaded for one Batch, stored at
    `pgns/<test id>/<batch id>.pgn.gz` under the instance's `/data`."""

    __tablename__ = "pgn_files"

    batch_id: Mapped[int] = mapped_column(
        ForeignKey("batches.id", ondelete="CASCADE"), primary_key=True
    )
    test_id: Mapped[int] = mapped_column(ForeignKey("tests.id", ondelete="CASCADE"), index=True)
    games: Mapped[int]
    bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_at: Mapped[datetime]


class SpsaState(Base):
    """An SPSA test's tuning state: its parameters, each with the constants derived for
    it at creation, the schedule settings, the current θ and the Iterations completed.

    `parameters` holds one `tuning.StoredParameter` per parameter, in order, and
    `theta` one float per parameter in the same order, integer parameters included.
    The test's `pairs` is its Iteration budget: one Iteration is one game pair.
    """

    __tablename__ = "spsa_states"

    test_id: Mapped[int] = mapped_column(
        ForeignKey("tests.id", ondelete="CASCADE"), primary_key=True
    )
    parameters: Mapped[list[dict[str, JsonValue]]] = mapped_column(JSONB)
    alpha: Mapped[float] = mapped_column(Float)
    gamma: Mapped[float] = mapped_column(Float)
    # A as a fraction of the Iterations, as the test was created with.
    a_ratio: Mapped[float] = mapped_column(Float)
    # A, in Iterations: the A-ratio times the test's Iterations.
    a_offset: Mapped[float] = mapped_column(Float)
    # The pairs each Perturbation covers; None for the automatic size.
    pairs_per_perturbation: Mapped[int | None]
    theta: Mapped[list[float]] = mapped_column(ARRAY(Float))
    # The pairs of every accepted Perturbation so far.
    iterations: Mapped[int] = mapped_column(server_default=text("0"))
    # The accepted Perturbations so far, and so the test's samples of θ.
    samples: Mapped[int] = mapped_column(server_default=text("0"))


@dataclass(frozen=True)
class Draw:
    """What a Perturbation is played with, fixed when it is drawn: the schedule index `k`,
    which is the test's completed Iterations then, plus one; each parameter's sign; and
    each side's value for it, in parameter order, whole for an integer parameter."""

    k: int
    signs: list[int]
    dev_options: list[float]
    base_options: list[float]


class Perturbation(Base):
    """A contiguous run of the pairs of an SPSA test's Batch, played with one set of signs
    and the exact option values they give Dev and Base.

    It is stored undrawn with its Batch, and drawn when its worker is about to play it. It
    is applied once, as a whole, when a report finishes all its pairs; its results are
    kept from then on. One whose Batch's lease ended before it finished is never applied,
    and its pairs go out again under a new Perturbation.
    """

    __tablename__ = "perturbations"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"), index=True)
    # Its `drawn`, in four columns; None until it is drawn.
    k: Mapped[int | None]
    signs: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    dev_options: Mapped[list[float] | None] = mapped_column(JSONB)
    base_options: Mapped[list[float] | None] = mapped_column(JSONB)
    pair_start: Mapped[int]
    pair_count: Mapped[int]
    # Set once it is applied, with its results from Dev's point of view.
    accepted_at: Mapped[datetime | None]
    pentanomial: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    wins: Mapped[int | None]
    losses: Mapped[int | None]
    draws: Mapped[int | None]

    @property
    def drawn(self) -> Draw | None:
        """What it is played with, once it is drawn."""
        if (
            self.k is None
            or self.signs is None
            or self.dev_options is None
            or self.base_options is None
        ):
            return None
        return Draw(self.k, list(self.signs), list(self.dev_options), list(self.base_options))

    @drawn.setter
    def drawn(self, draw: Draw) -> None:
        self.k, self.signs = draw.k, draw.signs
        self.dev_options, self.base_options = draw.dev_options, draw.base_options

    @property
    def results(self) -> PairResults | None:
        """Its pairs' results, once it is applied."""
        return _stored_results(self.pentanomial, self.wins, self.losses, self.draws)

    @results.setter
    def results(self, results: PairResults) -> None:
        self.pentanomial = list(results.pentanomial)
        self.wins, self.losses, self.draws = results.wins, results.losses, results.draws


class SpsaSample(Base):
    """θ after an accepted Perturbation, for an SPSA test's history: stamped with the
    Iterations completed, the games played and the time."""

    __tablename__ = "spsa_samples"
    # By time too, as each event finds the test's latest.
    __table_args__ = (Index("ix_spsa_samples_test_id_at", "test_id", "at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    test_id: Mapped[int] = mapped_column(ForeignKey("tests.id", ondelete="CASCADE"))
    iteration: Mapped[int]
    games: Mapped[int]
    at: Mapped[datetime]
    theta: Mapped[list[float]] = mapped_column(ARRAY(Float))


class DatagenPauseReason(enum.StrEnum):
    """Why the instance paused a Datagen run by itself. Stored as text, so a new reason
    needs no migration."""

    TRAINING_DATA_CAP = "training_data_cap"


class DatagenRun(Base):
    """A Datagen run. Like a Test it shares workers by priority and throughput, and it goes
    through the same states, but it plays Chunks of the Engine's own self-play games.

    A Chunk not yet accepted has no row: its seed follows from the run and its index
    (`plyforge.chunks`). The run's Training data is one file under the instance's `/data`,
    of which only the first `data_bytes` count (`plyforge.training_data`).
    """

    __tablename__ = "datagen_runs"
    __table_args__ = (
        CheckConstraint("throughput > 0", name="throughput_positive"),
        CheckConstraint("games_per_chunk > 0", name="games_per_chunk_positive"),
        # Its Network is one of its own Engine's.
        ForeignKeyConstraint(
            ["engine_id", "network_sha256"],
            ["networks.engine_id", "networks.sha256"],
            name="fk_datagen_runs_network_networks",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    state: Mapped[TestState] = mapped_column(_enum(TestState, "test_state"))
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    priority: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    throughput: Mapped[int] = mapped_column(default=100, server_default=text("100"))

    engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id"))
    profile_id: Mapped[int] = mapped_column(ForeignKey("build_profiles.id"))
    ref: Mapped[str] = mapped_column(String(255))
    sha: Mapped[str] = mapped_column(String(40))
    # Snapshots taken when the run was created, as a Test's are: the Build profile's name,
    # where the commit is fetched from, how it builds, as a `BuildSnapshot`, and the
    # Engine's command template.
    profile_name: Mapped[str] = mapped_column(String(64))
    repo_url: Mapped[str] = mapped_column(String(2048))
    build: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    command: Mapped[str] = mapped_column(Text)
    extra_args: Mapped[str] = mapped_column(Text)
    # The node count its `bench` must give; None when nobody typed one and the Build
    # profile doesn't check it against the commit.
    bench: Mapped[int | None]
    bench_typed: Mapped[bool]
    network_sha256: Mapped[str | None] = mapped_column(String(64))

    # It finishes once its accepted Chunks hold this many positions.
    target_positions: Mapped[int] = mapped_column(BigInteger)
    games_per_chunk: Mapped[int]
    # What its accepted Chunks add up to. `data_bytes` is the committed length of its
    # Training data's file, which may be longer while a Chunk is being appended, and 0 once
    # the Training data is deleted.
    chunks: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    games: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    positions: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    data_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    # When its Training data was deleted, after which it takes no more Chunks.
    data_deleted_at: Mapped[datetime | None]
    # Why the instance paused it; None when someone did, and once it is resumed or ends.
    pause_reason: Mapped[DatagenPauseReason | None] = mapped_column(_text_enum(DatagenPauseReason))

    author: Mapped[User] = relationship(lazy="selectin")
    engine: Mapped[Engine] = relationship(lazy="selectin")
    network: Mapped[Network | None] = relationship(
        primaryjoin="and_(Network.engine_id == foreign(DatagenRun.engine_id), "
        "Network.sha256 == foreign(DatagenRun.network_sha256))",
        viewonly=True,
        lazy="selectin",
    )
    blocks: Mapped[list[DatagenBlock]] = relationship(
        lazy="selectin", viewonly=True, order_by="DatagenBlock.created_at"
    )

    @property
    def work(self) -> WorkId:
        """The run, as the fairness rule knows it."""
        return WorkId(WorkKind.DATAGEN, self.id)


# A Test's Batches and Datagen runs' share their IDs, so an ID names one Batch, whichever
# kind it is, and the higher of two is the newer.
BATCH_IDS = Sequence("batches_id_seq")


class DatagenBatch(Base):
    """Chunks of a Datagen run leased to a worker, on all its CPUs, to play one per thread
    at a time."""

    __tablename__ = "datagen_batches"

    id: Mapped[int] = mapped_column(
        BATCH_IDS, server_default=BATCH_IDS.next_value(), primary_key=True
    )
    run_id: Mapped[int] = mapped_column(ForeignKey("datagen_runs.id"), index=True)
    worker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workers.id"), index=True)
    # The indexes of the Chunks leased, how many of them it had accepted, and the positions
    # in those: a user page adds them up, and a run may have tens of thousands of Chunks.
    chunks: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    chunks_accepted: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    positions: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    # As a Test's Batch has them.
    lane_threads: Mapped[int]
    lane_cpus: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    superseded: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_at: Mapped[datetime]
    lease_expires_at: Mapped[datetime]
    # When its latest report or Chunk arrived; None until the first.
    reported_at: Mapped[datetime | None]
    ended: Mapped[BatchEnd | None] = mapped_column(_enum(BatchEnd, "batch_end"))

    @property
    def work(self) -> WorkId:
        """What it was leased from, as the fairness rule knows it."""
        return WorkId(WorkKind.DATAGEN, self.run_id)


class DatagenChunk(Base):
    """A Chunk whose games are in its run's Training data."""

    __tablename__ = "datagen_chunks"

    run_id: Mapped[int] = mapped_column(ForeignKey("datagen_runs.id"), primary_key=True)
    index: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    # The Batch it was played in.
    batch_id: Mapped[int] = mapped_column(ForeignKey("datagen_batches.id"), index=True)
    positions: Mapped[int]
    bytes: Mapped[int]
    accepted_at: Mapped[datetime]


class DatagenBlockReason(enum.StrEnum):
    """Why a worker is Blocked from a Datagen run. Stored as text, so a new reason needs no
    migration."""

    BUILD_FAILED = "build_failed"
    BENCH_FAILED = "bench_failed"
    BENCH_MISMATCH = "bench_mismatch"
    # Its datagen exited with another status than 0, or wrote no file.
    DATAGEN_FAILED = "datagen_failed"
    # It uploaded a Chunk that fails the instance's checks.
    CHUNK_INVALID = "chunk_invalid"
    FILE_FAILED = "file_failed"


class BlockReason(enum.StrEnum):
    BENCH_MISMATCH = "bench_mismatch"
    BENCH_FAILED = "bench_failed"
    TOO_SLOW = "too_slow"
    BUILD_FAILED = "build_failed"
    TIME_LOSSES = "time_losses"
    FILE_FAILED = "file_failed"


class Side(enum.StrEnum):
    DEV = "dev"
    BASE = "base"


class TestBlock(Base):
    """A worker shut out of one test until it restarts or someone retries it.

    A bench mismatch records the side, the bench expected and the bench reported; a
    failed bench, the side and what went wrong; a worker too slow for the test, its
    NPS factor; a failed build, the side, what went wrong and the end of the build log;
    too many time losses, the worker's time forfeits and games on the test; a file the
    worker couldn't fetch or verify, its SHA-256 and what went wrong.
    """

    __tablename__ = "test_blocks"

    test_id: Mapped[int] = mapped_column(
        ForeignKey("tests.id", ondelete="CASCADE"), primary_key=True
    )
    worker_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workers.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    reason: Mapped[BlockReason] = mapped_column(_enum(BlockReason, "block_reason"))
    side: Mapped[Side | None] = mapped_column(_enum(Side, "side"))
    expected: Mapped[int | None]
    # The node count each slot reported, which may differ from slot to slot.
    reported: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    nps_factor: Mapped[float | None] = mapped_column(Float)
    detail: Mapped[str | None] = mapped_column(Text)
    # A failed build's last 64 KB of output. Deleted with the Block, or with the test.
    log: Mapped[str | None] = mapped_column(Text)
    time_forfeits: Mapped[int | None]
    games: Mapped[int | None]
    # The SHA-256 of a file the worker couldn't fetch or verify.
    file: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime]


class DatagenBlock(Base):
    """A worker shut out of one Datagen run until it restarts or someone retries it.

    A bench mismatch records the bench expected and the one each thread reported; a failed
    build, bench or datagen, what went wrong and the end of its output; a Chunk that fails
    the instance's checks, which Chunk and why; a file the worker couldn't fetch or verify,
    its SHA-256 and what went wrong.
    """

    __tablename__ = "datagen_blocks"

    run_id: Mapped[int] = mapped_column(ForeignKey("datagen_runs.id"), primary_key=True)
    worker_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workers.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    reason: Mapped[DatagenBlockReason] = mapped_column(_text_enum(DatagenBlockReason))
    expected: Mapped[int | None]
    reported: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    detail: Mapped[str | None] = mapped_column(Text)
    log: Mapped[str | None] = mapped_column(Text)
    file: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime]

    worker: Mapped[Worker] = relationship(lazy="joined")


class AuditAction(enum.StrEnum):
    """What an audit entry records. Stored as text, so a new action needs no migration."""

    TEST_CREATED = "test.created"
    TEST_PAUSED = "test.paused"
    TEST_RESUMED = "test.resumed"
    TEST_EDITED = "test.edited"
    TEST_FINISHED = "test.finished"
    TEST_CANCELLED = "test.cancelled"
    TEST_DELETED = "test.deleted"
    TEST_VERDICT = "test.verdict"
    TEST_WORKER_BLOCKED = "test.worker_blocked"
    TEST_WORKER_UNBLOCKED = "test.worker_unblocked"
    TEST_PGNS_DELETED = "test.pgns_deleted"
    DATAGEN_RUN_CREATED = "datagen_run.created"
    DATAGEN_RUN_PAUSED = "datagen_run.paused"
    DATAGEN_RUN_RESUMED = "datagen_run.resumed"
    DATAGEN_RUN_EDITED = "datagen_run.edited"
    # By someone, or at its target by the instance.
    DATAGEN_RUN_FINISHED = "datagen_run.finished"
    DATAGEN_RUN_CANCELLED = "datagen_run.cancelled"
    DATAGEN_RUN_WORKER_BLOCKED = "datagen_run.worker_blocked"
    DATAGEN_RUN_WORKER_UNBLOCKED = "datagen_run.worker_unblocked"
    DATAGEN_RUN_TRAINING_DATA_DELETED = "datagen_run.training_data_deleted"
    ENGINE_CREATED = "engine.created"
    ENGINE_EDITED = "engine.edited"
    ENGINE_ARCHIVED = "engine.archived"
    ENGINE_UNARCHIVED = "engine.unarchived"
    ENGINE_CREDENTIAL_SET = "engine.credential_set"
    ENGINE_CREDENTIAL_REMOVED = "engine.credential_removed"
    ENGINE_FORK_SET = "engine.fork_set"
    ENGINE_FORK_REMOVED = "engine.fork_removed"
    ENGINE_OWNER_ADDED = "engine.owner_added"
    ENGINE_OWNER_REMOVED = "engine.owner_removed"
    ENGINE_DEFAULTS_CHANGED = "engine.defaults_changed"
    ENGINE_DEFAULT_NETWORK_SET = "engine.default_network_set"
    PRESET_CREATED = "preset.created"
    PRESET_EDITED = "preset.edited"
    PRESET_DELETED = "preset.deleted"
    BUILD_PROFILE_CREATED = "build_profile.created"
    BUILD_PROFILE_EDITED = "build_profile.edited"
    BUILD_PROFILE_DELETED = "build_profile.deleted"
    INSTANCE_SETTINGS_CHANGED = "instance.settings_changed"
    INSTANCE_DEFAULTS_CHANGED = "instance.defaults_changed"
    # `plyforge access` took access back, as after restoring an older backup.
    INSTANCE_SESSIONS_ENDED = "instance.sessions_ended"
    INSTANCE_TOKENS_REVOKED = "instance.tokens_revoked"
    INSTANCE_LINKS_REVOKED = "instance.links_revoked"
    INSTANCE_SECRET_REPLACED = "instance.secret_replaced"  # noqa: S105  # an action, not a secret
    USER_REGISTERED = "user.registered"
    USER_APPROVED = "user.approved"
    USER_REJECTED = "user.rejected"
    USER_ROLE_CHANGED = "user.role_changed"
    USER_DATAGEN_GRANTED = "user.datagen_granted"
    USER_DATAGEN_REVOKED = "user.datagen_revoked"
    USER_DEACTIVATED = "user.deactivated"
    USER_REACTIVATED = "user.reactivated"
    USER_PASSWORD_RESET_CREATED = "user.password_reset_created"  # noqa: S105  # an action, not a secret
    USER_PASSWORD_RESET_USED = "user.password_reset_used"  # noqa: S105  # an action, not a secret
    USER_PASSWORD_CHANGED = "user.password_changed"  # noqa: S105  # an action, not a secret
    USER_GITHUB_LINKED = "user.github_linked"
    USER_GITHUB_UNLINKED = "user.github_unlinked"
    INVITE_CREATED = "invite.created"
    INVITE_REVOKED = "invite.revoked"
    WORKER_TOKEN_CREATED = "worker_token.created"  # noqa: S105  # an action, not a secret
    WORKER_TOKEN_REVOKED = "worker_token.revoked"  # noqa: S105  # an action, not a secret
    API_TOKEN_CREATED = "api_token.created"  # noqa: S105  # an action, not a secret
    API_TOKEN_REVOKED = "api_token.revoked"  # noqa: S105  # an action, not a secret
    WORKER_REGISTERED = "worker.registered"
    WORKER_PINS_CHANGED = "worker.pins_changed"
    WORKER_DISABLED = "worker.disabled"
    WORKER_ENABLED = "worker.enabled"
    BOOK_CREATED = "book.created"
    # Its file was removed; its row stays so old tests still show what they used.
    BOOK_DELETED = "book.deleted"
    # Its file came back with the same plain text, so tests may choose it again: after
    # it went missing, or after someone deleted it.
    BOOK_RESTORED = "book.restored"
    NETWORK_CREATED = "network.created"
    # Its file was removed, unless another Engine's live Network has the same file; its
    # row stays so old tests still show what they used.
    NETWORK_DELETED = "network.deleted"
    # Its file came back by an upload of the same file, after it went missing or after
    # someone deleted it.
    NETWORK_RESTORED = "network.restored"
    WEBHOOK_CREATED = "webhook.created"
    WEBHOOK_EDITED = "webhook.edited"
    WEBHOOK_DELETED = "webhook.deleted"
    WEBHOOK_SECRET_REGENERATED = "webhook.secret_regenerated"  # noqa: S105  # an action, not a secret
    # An admin sent it a test event, or sent one of its deliveries again.
    WEBHOOK_TEST_SENT = "webhook.test_sent"
    WEBHOOK_REDELIVERED = "webhook.redelivered"
    # Its deliveries had only failed for WEBHOOK_FAILING_LIMIT, so the instance turned
    # it off.
    WEBHOOK_AUTO_DISABLED = "webhook.auto_disabled"


class AuditSubject(enum.StrEnum):
    """The kind of thing an audit entry is about."""

    TEST = "test"
    DATAGEN_RUN = "datagen_run"
    ENGINE = "engine"
    INSTANCE = "instance"
    USER = "user"
    INVITE = "invite"
    WORKER_TOKEN = "worker_token"  # noqa: S105  # a kind of subject, not a secret
    API_TOKEN = "api_token"  # noqa: S105  # a kind of subject, not a secret
    WORKER = "worker"
    BOOK = "book"
    NETWORK = "network"
    WEBHOOK = "webhook"


class AuditEntry(Base):
    """Who changed what, and when.

    The subject is kept by kind, ID and a label as it was at the time, with no foreign
    key, so an entry outlives what it is about: a deleted test's entries stay in the
    log. `in_log` says whether the instance-wide audit log shows it; entries only a
    test's History shows, such as its own author pausing it or a verdict, leave it off.
    """

    __tablename__ = "audit_entries"
    __table_args__ = (
        # Both lists read newest first: by when, then by ID for entries made at once.
        Index("ix_audit_entries_subject", "subject_type", "subject_id", "at", "id"),
        Index("ix_audit_entries_in_log", "at", "id", postgresql_where=text("in_log")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime]
    # Who did it; None for the instance itself, as when a worker is Blocked.
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # Their username then, for an account since deleted, as a rejected one is.
    actor_name: Mapped[str | None] = mapped_column(String(39))
    # The label of the write token the change was made with, if any.
    token_label: Mapped[str | None] = mapped_column(String(100))
    action: Mapped[AuditAction] = mapped_column(_text_enum(AuditAction), index=True)
    subject_type: Mapped[AuditSubject] = mapped_column(_text_enum(AuditSubject))
    subject_id: Mapped[str | None] = mapped_column(String(64))
    subject_label: Mapped[str | None] = mapped_column(String(255))
    # What changed, by action, such as `{"from": 0, "to": 5}`. Never a secret's value.
    details: Mapped[dict[str, JsonValue]] = mapped_column(JSONB, server_default="{}")
    in_log: Mapped[bool]

    actor: Mapped[User | None] = relationship(lazy="selectin")


class WebhookEventType(enum.StrEnum):
    """What a webhook may be told of. Stored as text, so a new type needs no migration."""

    TEST_CREATED = "test.created"
    # Its first pair was reported.
    TEST_STARTED = "test.started"
    # It ended by itself: by its verdict or at its last pair.
    TEST_FINISHED = "test.finished"
    # Someone ended it: finished it by hand or cancelled it.
    TEST_STOPPED = "test.stopped"
    TEST_PAUSED = "test.paused"
    TEST_RESUMED = "test.resumed"
    # A worker was Blocked from it, which may show its "Build failing" badge.
    TEST_PROBLEM = "test.problem"
    DATAGEN_RUN_CREATED = "datagen_run.created"
    # Its first Chunk was accepted.
    DATAGEN_RUN_STARTED = "datagen_run.started"
    # It reached its target, also by an edit that lowered it.
    DATAGEN_RUN_FINISHED = "datagen_run.finished"
    # Someone finished it short of its target or cancelled it.
    DATAGEN_RUN_STOPPED = "datagen_run.stopped"
    # By someone, or by the instance when Training data reached its cap.
    DATAGEN_RUN_PAUSED = "datagen_run.paused"
    DATAGEN_RUN_RESUMED = "datagen_run.resumed"
    # A worker was Blocked from it.
    DATAGEN_RUN_PROBLEM = "datagen_run.problem"
    WORKER_DISABLED = "worker.disabled"
    WORKER_ENABLED = "worker.enabled"
    # Not seen past the instance's inactive threshold.
    WORKER_OFFLINE = "worker.offline"
    # Sent only by Send test event, to one webhook.
    WEBHOOK_TEST = "webhook.test"


# The types a webhook may subscribe to: all but the test event.
SUBSCRIBABLE_EVENTS = tuple(t for t in WebhookEventType if t != WebhookEventType.WEBHOOK_TEST)
# What a new webhook is told of unless it says otherwise.
DEFAULT_EVENTS = tuple(
    t for t in SUBSCRIBABLE_EVENTS if t.value.startswith(("test.", "datagen_run."))
)


class WebhookFormat(enum.StrEnum):
    """How a webhook's deliveries are shaped: the signed envelope, or a chat message."""

    JSON = "json"
    DISCORD = "discord"
    SLACK = "slack"


class DeliveryState(enum.StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    # Out of attempts, or given up because its webhook was turned off or deleted.
    FAILED = "failed"


class Webhook(Base):
    """An admin's instance-wide webhook: where events go, which ones and in what form."""

    __tablename__ = "webhooks"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    url: Mapped[str] = mapped_column(String(2048))
    format: Mapped[WebhookFormat] = mapped_column(_text_enum(WebhookFormat))
    # `whsec_` and the base64 of the signing key. Kept as is: signing needs it.
    secret: Mapped[str] = mapped_column(String(100))
    event_types: Mapped[list[str]] = mapped_column(JSONB)
    # Filters, empty for any: the Engines (by ID) that either side of a test, or a Datagen
    # run, uses, and for `test.*` events only, the test types.
    engine_ids: Mapped[list[int]] = mapped_column(JSONB)
    test_types: Mapped[list[str]] = mapped_column(JSONB)
    enabled: Mapped[bool]
    # When its deliveries started failing with no success since; None while they succeed.
    failing_since: Mapped[datetime | None]
    # Set when the instance turned it off for failing, until an admin turns it back on.
    auto_disabled_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class WebhookEvent(Base):
    """Something that happened, queued for the webhooks it matched. Its payload is
    rendered in the transaction of the change it tells of, so every webhook and every
    attempt send the same snapshot of that moment, even once what it is about has
    changed again or been deleted."""

    __tablename__ = "webhook_events"

    # The message ID receivers deduplicate by, across retries and redeliveries.
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    type: Mapped[WebhookEventType] = mapped_column(_text_enum(WebhookEventType))
    at: Mapped[datetime]
    # The Generic JSON envelope, and the title, result line and link of a chat message.
    envelope: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    message: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class WebhookDelivery(Base):
    """One event's delivery to one webhook, retried until it succeeds or runs out of
    attempts. Kept for DELIVERY_LOG_DAYS."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        Index(
            "ix_webhook_deliveries_due",
            "next_attempt_at",
            postgresql_where=text("state = 'pending'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    webhook_id: Mapped[int] = mapped_column(
        ForeignKey("webhooks.id", ondelete="CASCADE"), index=True
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("webhook_events.id", ondelete="CASCADE"), index=True
    )
    state: Mapped[DeliveryState] = mapped_column(_text_enum(DeliveryState))
    # Asked for by an admin, by Send test event or Redeliver: sent even to a webhook
    # that is turned off.
    manual: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(index=True)
    # When to try next, while pending.
    next_attempt_at: Mapped[datetime | None]
    # Each attempt: `at`, `status_code` (None when no response came) and `snippet`, the
    # start of the response body or what went wrong.
    attempts: Mapped[list[dict[str, JsonValue]]] = mapped_column(JSONB)

    event: Mapped[WebhookEvent] = relationship(lazy="joined")
