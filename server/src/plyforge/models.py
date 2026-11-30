"""ORM models. They stay separate from the Pydantic API and protocol models."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012  # SQLAlchemy's documented class-level mapping


class Role(enum.StrEnum):
    MEMBER = "member"
    APPROVER = "approver"
    ADMIN = "admin"


class UserStatus(enum.StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    DEACTIVATED = "deactivated"


def _enum(cls: type[enum.StrEnum], name: str) -> Enum:
    return Enum(cls, name=name, values_callable=lambda members: [m.value for m in members])


class InstanceState(Base):
    """The single row of instance-wide secrets created on first start."""

    __tablename__ = "instance_state"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    session_secret: Mapped[bytes] = mapped_column(LargeBinary)
    # Keyed hash of the current one-time setup token; None once an admin exists.
    setup_token_hash: Mapped[bytes | None] = mapped_column(LargeBinary)


class InstanceSettings(Base):
    """The single row of instance-wide settings, created on first start with defaults."""

    __tablename__ = "instance_settings"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    # How long a Batch should take to play.
    batch_minutes: Mapped[int] = mapped_column(default=15, server_default=text("15"))


class User(Base):
    __tablename__ = "users"
    __table_args__ = (Index("uq_users_username_lower", text("lower(username)"), unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(39))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(_enum(Role, "role"))
    status: Mapped[UserStatus] = mapped_column(_enum(UserStatus, "user_status"))
    created_at: Mapped[datetime]


class Session(Base):
    """A browser sign-in. Only a keyed hash of the cookie value is stored."""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]


class Engine(Base):
    """A registered git repo. Its Revisions resolve against a bare mirror on `/data`."""

    __tablename__ = "engines"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    repo_url: Mapped[str] = mapped_column(String(2048))
    default_base_ref: Mapped[str] = mapped_column(String(255))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]

    build_profiles: Mapped[list[BuildProfile]] = relationship(
        order_by="BuildProfile.id", lazy="selectin"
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
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64))
    is_default: Mapped[bool]
    # Where `make` runs, relative to the repository root.
    build_dir: Mapped[str] = mapped_column(String(255))


class TestType(enum.StrEnum):
    FIXED_GAMES = "fixed_games"


class TestState(enum.StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    FINISHED = "finished"


class Test(Base):
    """A Fixed-games test. Each side records the typed Revision and the commit it pinned."""

    __tablename__ = "tests"

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[TestType] = mapped_column(_enum(TestType, "test_type"))
    state: Mapped[TestState] = mapped_column(_enum(TestState, "test_state"))
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]

    dev_engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id"))
    dev_profile_id: Mapped[int] = mapped_column(ForeignKey("build_profiles.id"))
    dev_ref: Mapped[str] = mapped_column(String(255))
    dev_sha: Mapped[str] = mapped_column(String(40))
    base_engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id"))
    base_profile_id: Mapped[int] = mapped_column(ForeignKey("build_profiles.id"))
    base_ref: Mapped[str] = mapped_column(String(255))
    base_sha: Mapped[str] = mapped_column(String(40))

    tc: Mapped[str] = mapped_column(String(64))
    pairs: Mapped[int]
    # Shuffles the Book: pair n plays position n of the shuffled order, wrapping.
    opening_seed: Mapped[int]

    dev_engine: Mapped[Engine] = relationship(foreign_keys=[dev_engine_id], lazy="selectin")
    dev_profile: Mapped[BuildProfile] = relationship(foreign_keys=[dev_profile_id], lazy="selectin")
    base_engine: Mapped[Engine] = relationship(foreign_keys=[base_engine_id], lazy="selectin")
    base_profile: Mapped[BuildProfile] = relationship(
        foreign_keys=[base_profile_id], lazy="selectin"
    )
    batches: Mapped[list[Batch]] = relationship(order_by="Batch.id", lazy="selectin")

    @property
    def pentanomial(self) -> list[int]:
        """The finished pairs of every Batch, by Dev's points: LL, LD, WL+DD, WD, WW."""
        totals = [0] * 5
        for batch in self.batches:
            totals = [a + b for a, b in zip(totals, batch.pentanomial, strict=True)]
        return totals


class ResultsPoint(Base):
    """A test's totals after a report that finished new pairs, for its history charts."""

    __tablename__ = "results_points"

    id: Mapped[int] = mapped_column(primary_key=True)
    test_id: Mapped[int] = mapped_column(ForeignKey("tests.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime]
    # The test's pentanomial over every finished pair at that moment.
    pentanomial: Mapped[list[int]] = mapped_column(ARRAY(Integer))


class WorkerToken(Base):
    """A secret a member's workers connect with. Only a keyed hash is stored."""

    __tablename__ = "worker_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    label: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]


class Worker(Base):
    """A machine, identified by the UUID it created on its first run."""

    __tablename__ = "workers"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    token_id: Mapped[int] = mapped_column(ForeignKey("worker_tokens.id"))
    version: Mapped[str] = mapped_column(String(64))
    capabilities: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]


class Batch(Base):
    """Pairs leased to one worker, with the latest cumulative report it sent."""

    __tablename__ = "batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    test_id: Mapped[int] = mapped_column(ForeignKey("tests.id", ondelete="CASCADE"), index=True)
    worker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workers.id"), index=True)
    pair_start: Mapped[int]
    pair_count: Mapped[int]
    concurrency: Mapped[int]
    created_at: Mapped[datetime]
    lease_expires_at: Mapped[datetime]
    # The latest report, from Dev's point of view and counting finished pairs only.
    # `finished` holds their pair numbers as ranges, such as `0-41,43,45`.
    finished: Mapped[str] = mapped_column(Text, server_default="")
    pentanomial: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    wins: Mapped[int] = mapped_column(default=0)
    losses: Mapped[int] = mapped_column(default=0)
    draws: Mapped[int] = mapped_column(default=0)
    endings: Mapped[dict[str, int]] = mapped_column(JSONB)
