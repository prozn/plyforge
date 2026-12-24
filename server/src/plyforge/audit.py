"""The audit log: who changed what across the instance, and the History of each test and
Datagen run.

Changes people make through the API are recorded with an `Auditor`, which knows who
made them and with which write token. Changes made outside a signed-in request (joining,
a worker connecting) and those the instance makes itself, such as Blocking a worker or
giving a verdict, use `record` or `record_test_event`. Either way the entry joins the change's
transaction, so it is kept exactly when the change is.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from plyforge.fairness import WorkKind
from plyforge.models import AuditAction, AuditEntry, AuditSubject

if TYPE_CHECKING:
    from datetime import datetime

    from pydantic import JsonValue
    from sqlalchemy import ColumnElement
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.clock import Clock
    from plyforge.fairness import WorkId
    from plyforge.models import (
        ApiToken,
        Book,
        DatagenRun,
        Engine,
        Invite,
        Network,
        Test,
        User,
        Webhook,
        Worker,
        WorkerToken,
    )


# The longest label an entry keeps; a longer one, such as a test's with long refs, is cut.
LABEL_LENGTH = 255


@dataclass(frozen=True)
class Subject:
    """What an entry is about: its kind, its ID and how it was labelled at the time."""

    type: AuditSubject
    id: str | None = None
    label: str | None = None

    def __post_init__(self) -> None:
        if self.label is not None and len(self.label) > LABEL_LENGTH:
            object.__setattr__(self, "label", self.label[:LABEL_LENGTH])


def of_test(test: Test) -> Subject:
    label = f"{test.dev_engine.slug} {test.dev_ref} vs {test.base_ref}"
    return Subject(AuditSubject.TEST, str(test.id), label)


def of_datagen_run(run: DatagenRun) -> Subject:
    return Subject(AuditSubject.DATAGEN_RUN, str(run.id), f"{run.engine.slug} {run.ref}")


def of_user(user: User) -> Subject:
    return Subject(AuditSubject.USER, str(user.id), user.username)


def of_engine(engine: Engine) -> Subject:
    return Subject(AuditSubject.ENGINE, str(engine.id), engine.slug)


def of_invite(invite: Invite) -> Subject:
    return Subject(AuditSubject.INVITE, str(invite.id), invite.role.value)


def of_worker_token(token: WorkerToken) -> Subject:
    return Subject(AuditSubject.WORKER_TOKEN, str(token.id), token.label)


def of_api_token(token: ApiToken) -> Subject:
    return Subject(AuditSubject.API_TOKEN, str(token.id), token.label)


def of_worker(worker: Worker) -> Subject:
    return Subject(AuditSubject.WORKER, str(worker.id), worker.name)


def of_book(book: Book) -> Subject:
    return Subject(AuditSubject.BOOK, book.sha256, book.name)


def of_network(network: Network) -> Subject:
    """A Network, by its row: its hash may name Networks of other Engines too."""
    return Subject(AuditSubject.NETWORK, str(network.id), network.name)


def of_webhook(webhook: Webhook) -> Subject:
    return Subject(AuditSubject.WEBHOOK, str(webhook.id), webhook.name)


INSTANCE = Subject(AuditSubject.INSTANCE)

# What an entry's details hold for a credential that was set or replaced: never its value.
CREDENTIAL_SET = "set"


def record(  # noqa: PLR0913  # one keyword per column an entry may set
    db: AsyncSession,
    at: datetime,
    action: AuditAction,
    subject: Subject,
    *,
    actor: User | None = None,
    token_label: str | None = None,
    details: dict[str, JsonValue] | None = None,
    in_log: bool = True,
) -> None:
    """Add an entry to the session, to be committed with the change it records.

    `actor` None means the instance did it. `in_log` False keeps the entry out of the
    instance-wide log, for a test's History only."""
    db.add(
        AuditEntry(
            at=at,
            actor=actor,
            actor_name=None if actor is None else actor.username,
            token_label=token_label,
            action=action,
            subject_type=subject.type,
            subject_id=subject.id,
            subject_label=subject.label,
            details=details or {},
            in_log=in_log,
        )
    )


def record_test_event(
    db: AsyncSession,
    at: datetime,
    action: AuditAction,
    test: Test,
    details: dict[str, JsonValue],
) -> None:
    """Note in the test's History something the instance did to it by itself, such as
    Blocking a worker or giving its verdict. The instance-wide log leaves these out."""
    record(db, at, action, of_test(test), details=details, in_log=False)


def record_datagen_run_event(
    db: AsyncSession,
    at: datetime,
    action: AuditAction,
    run: DatagenRun,
    details: dict[str, JsonValue],
) -> None:
    """Note in the Datagen run's History something the instance did to it by itself, as
    `record_test_event` does for a test."""
    record(db, at, action, of_datagen_run(run), details=details, in_log=False)


def history_of(work: WorkId) -> list[ColumnElement[bool]]:
    """The conditions on the entries of a test's or Datagen run's History."""
    kind = _WORK_SUBJECTS[work.kind]
    return [AuditEntry.subject_type == kind, AuditEntry.subject_id == str(work.id)]


_WORK_SUBJECTS = {
    WorkKind.TEST: AuditSubject.TEST,
    WorkKind.DATAGEN: AuditSubject.DATAGEN_RUN,
}


@dataclass(frozen=True)
class Auditor:
    """Records the changes one API request makes: by its signed-in account, at the
    instance's time, with the label of the write token it carries, if any."""

    db: AsyncSession
    clock: Clock
    actor: User
    token_label: str | None = None

    def record(
        self,
        action: AuditAction,
        subject: Subject,
        *,
        details: dict[str, JsonValue] | None = None,
        in_log: bool = True,
    ) -> None:
        record(
            self.db,
            self.clock.now(),
            action,
            subject,
            actor=self.actor,
            token_label=self.token_label,
            details=details,
            in_log=in_log,
        )

    def test_change(
        self,
        action: AuditAction,
        test: Test,
        *,
        details: dict[str, JsonValue] | None = None,
        always_log: bool = False,
    ) -> None:
        """A change to a test, which its History shows. The instance-wide log shows it
        too when someone other than its author made it, or with `always_log`."""
        in_log = always_log or self.actor.id != test.author_id
        self.record(action, of_test(test), details=details, in_log=in_log)

    def datagen_run_change(
        self,
        action: AuditAction,
        run: DatagenRun,
        *,
        details: dict[str, JsonValue] | None = None,
        always_log: bool = False,
    ) -> None:
        """A change to a Datagen run, which the instance-wide log shows, as for a Test, when
        someone other than its author made it, or with `always_log`."""
        in_log = always_log or self.actor.id != run.author_id
        self.record(action, of_datagen_run(run), details=details, in_log=in_log)
