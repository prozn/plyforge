"""FastAPI dependencies shared by the route modules."""

import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import ExitStack, asynccontextmanager
from dataclasses import dataclass
from http import HTTPStatus
from typing import Annotated

from anyio.abc import ObjectReceiveStream
from fastapi import Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from plyforge.api.schemas import InstanceEvent
from plyforge.api.worker_views import publish_worker
from plyforge.api_tokens import use_api_token
from plyforge.audit import Auditor
from plyforge.auth import session_key, session_user
from plyforge.csrf import SAFE_METHODS
from plyforge.defaults import SchedulingSetting
from plyforge.events import PublicStreamLimit
from plyforge.fairness import WorkId, WorkKind
from plyforge.models import (
    ApiToken,
    DatagenRun,
    Engine,
    EngineSlug,
    InstanceSettings,
    Role,
    Test,
    TestState,
    TokenScope,
    User,
    UserStatus,
    Worker,
    WorkerToken,
)
from plyforge.permissions import has_role, may_control, may_generate_data
from plyforge.problems import Problem, ValidationIssue
from plyforge.services import Services
from plyforge.workers import note_refused_protocol, worker_token_hash
from plyforge_protocol import (
    PROTOCOL_VERSION,
    PROTOCOL_VERSION_HEADER,
    WORKER_ID_HEADER,
    ProblemType,
)


def get_services(request: Request) -> Services:
    services = request.app.state.services
    if not isinstance(services, Services):
        raise TypeError("no Instance is bound to the app: see bind_instance")
    return services


ServicesDep = Annotated[Services, Depends(get_services)]


async def get_db(services: ServicesDep) -> AsyncIterator[AsyncSession]:
    async with services.database.session() as session:
        yield session


Db = Annotated[AsyncSession, Depends(get_db)]


# The only paths an API token signs in on; worker tokens have `/worker` to themselves.
API_PREFIX = "/api/v1/"


@dataclass(frozen=True)
class Caller:
    """Who a request is from: an account, signed in by session or by an API token."""

    user: User
    # The API token the request carries; None when it is signed in by session.
    token: ApiToken | None = None

    @property
    def token_label(self) -> str | None:
        """What the audit log notes changes made with the request's token as."""
        return None if self.token is None else self.token.label


async def _authenticate(
    request: Request, response: Response, db: AsyncSession, services: Services
) -> Caller | None:
    scheme, _, secret = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        user = await session_user(db, services, request, response)
        return None if user is None else Caller(user)
    # The CSRF check trusts bearer requests, so the cookie must never sign one in.
    if not request.url.path.startswith(API_PREFIX):
        raise Problem(
            HTTPStatus.UNAUTHORIZED,
            "token-not-accepted",
            f"API tokens work only on {API_PREFIX}. Sign in to continue.",
        )
    found = await use_api_token(db, services, secret)
    if found is None:
        raise Problem(
            HTTPStatus.UNAUTHORIZED,
            "token-invalid",
            "This API token is not valid. It may have expired or been revoked.",
        )
    token, user = found
    if token.scope == TokenScope.READ and request.method not in SAFE_METHODS:
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "token-read-only",
            "This API token is read-only: it may only GET, event streams included.",
        )
    return Caller(user, token)


def _approved(user: User) -> User:
    if user.status == UserStatus.PENDING:
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "awaiting-approval",
            "Your account is waiting for an admin to approve it.",
        )
    return user


async def get_optional_caller(
    request: Request, response: Response, db: Db, services: ServicesDep
) -> Caller | None:
    return await _authenticate(request, response, db, services)


OptionalCaller = Annotated[Caller | None, Depends(get_optional_caller)]


async def get_caller(caller: OptionalCaller) -> Caller:
    """Who the request is from, even an account still awaiting approval."""
    if caller is None:
        raise sign_in_required()
    return caller


def sign_in_required() -> Problem:
    return Problem(HTTPStatus.UNAUTHORIZED, "unauthenticated", "Sign in to continue.")


async def admits_public_read(
    request: Request, db: AsyncSession, *, opening_stream: bool = False
) -> bool:
    """Share the middleware's admission decision with REST dependencies."""
    if request.method != "GET":
        return False
    if not opening_stream and getattr(request.state, "public_read_admitted", False) is True:
        return True
    # Register streams under a shared row lock so closing the Public view also
    # ends streams registered while the setting is being changed.
    lock = {"read": True} if opening_stream else None
    admitted = (await db.get_one(InstanceSettings, 1, with_for_update=lock)).public_view
    request.state.public_read_admitted = admitted
    return admitted


async def _view_member(
    request: Request, db: AsyncSession, caller: Caller | None, *, opening_stream: bool = False
) -> User | None:
    if caller is not None and caller.user.status == UserStatus.ACTIVE:
        return caller.user
    if await admits_public_read(request, db, opening_stream=opening_stream):
        return None
    if caller is not None:
        return _approved(caller.user)
    raise sign_in_required()


async def get_viewer(request: Request, db: Db, caller: OptionalCaller) -> User | None:
    """The member, or None when this GET is admitted to the Public view."""
    return await _view_member(request, db, caller)


Viewer = Annotated[User | None, Depends(get_viewer)]


CurrentCaller = Annotated[Caller, Depends(get_caller)]


async def get_signed_in_user(caller: CurrentCaller) -> User:
    """The signed-in account, even one still awaiting approval."""
    return caller.user


SignedInUser = Annotated[User, Depends(get_signed_in_user)]


async def get_current_user(user: SignedInUser) -> User:
    """The signed-in member, whose account is approved."""
    return _approved(user)


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_auditor(
    user: CurrentUser, caller: CurrentCaller, db: Db, services: ServicesDep
) -> Auditor:
    """Records the signed-in member's changes in the audit log, with the label of the
    write token they were made with, if any."""
    return Auditor(db, services.clock, user, token_label=caller.token_label)


CurrentAuditor = Annotated[Auditor, Depends(get_auditor)]


def require_session(caller: Caller) -> None:
    """Refuse a request made with an API token: no token may make or revoke tokens, or
    set a password or an Engine credential, or a leaked one could do more harm."""
    if caller.token is not None:
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "session-required",
            "API tokens can't do that. Sign in to the web UI instead.",
        )


async def get_session_auditor(auditor: CurrentAuditor, caller: CurrentCaller) -> Auditor:
    """Records the changes of a member signed in by session, refusing API tokens."""
    require_session(caller)
    return auditor


SessionAuditor = Annotated[Auditor, Depends(get_session_auditor)]


async def get_approver(user: CurrentUser) -> User:
    if not has_role(user, Role.APPROVER):
        raise Problem(
            HTTPStatus.FORBIDDEN, "approver-only", "Only approvers and admins may do that."
        )
    return user


ApproverUser = Annotated[User, Depends(get_approver)]


def check_datagen_permission(user: User, loc: list[str | int] | None = None) -> None:
    """Refuse someone without the datagen permission, at the field `loc` that asked for
    what needs it, if one did."""
    if may_generate_data(user):
        return
    type_ = "datagen-permission-required"
    detail = "Only members with the datagen permission may do that. An admin can grant it."
    raise Problem(
        HTTPStatus.FORBIDDEN,
        type_,
        detail,
        errors=None if loc is None else [ValidationIssue(loc=loc, msg=detail, type=type_)],
    )


async def get_datagen_auditor(auditor: CurrentAuditor) -> Auditor:
    """Records the changes of a member with the datagen permission, refusing others."""
    check_datagen_permission(auditor.actor)
    return auditor


DatagenAuditor = Annotated[Auditor, Depends(get_datagen_auditor)]


async def get_admin(user: CurrentUser) -> User:
    if not has_role(user, Role.ADMIN):
        raise Problem(HTTPStatus.FORBIDDEN, "admin-only", "Only admins may do that.")
    return user


AdminUser = Annotated[User, Depends(get_admin)]


async def get_admin_auditor(
    user: AdminUser, caller: CurrentCaller, db: Db, services: ServicesDep
) -> Auditor:
    """Records an admin's changes in the audit log, refusing anyone else."""
    return Auditor(db, services.clock, user, token_label=caller.token_label)


AdminAuditor = Annotated[Auditor, Depends(get_admin_auditor)]


async def get_admin_session_auditor(auditor: AdminAuditor, caller: CurrentCaller) -> Auditor:
    """Records the changes of an admin signed in by session, refusing API tokens and
    everyone else."""
    require_session(caller)
    return auditor


AdminSessionAuditor = Annotated[Auditor, Depends(get_admin_session_auditor)]


ENGINES_PREFIX = "/api/v1/engines"


def _not_found(slug: str) -> Problem:
    return Problem(HTTPStatus.NOT_FOUND, "engine-not-found", f"No Engine is called {slug}.")


async def find_engine(db: Db, slug: str) -> Engine:
    """The Engine called `slug` now, or once before it was renamed."""
    engine = await db.scalar(select(Engine).where(Engine.slug == slug))
    if engine is None:
        engine = await db.scalar(
            select(Engine)
            .join(EngineSlug, EngineSlug.engine_id == Engine.id)
            .where(EngineSlug.slug == slug)
        )
    if engine is None:
        raise _not_found(slug)
    return engine


async def get_path_engine(db: Db, request: Request, slug: str, _: Viewer) -> Engine:
    """The Engine a route's path names. Under a slug it was renamed from, the route
    redirects to the same path under its slug now."""
    engine = await find_engine(db, slug)
    if engine.slug != slug:
        prefix = f"{ENGINES_PREFIX}/{slug}"
        path = f"{ENGINES_PREFIX}/{engine.slug}{request.url.path.removeprefix(prefix)}"
        location = f"{path}?{request.url.query}" if request.url.query else path
        raise Problem(
            HTTPStatus.PERMANENT_REDIRECT,
            "engine-moved",
            f"{slug} is now called {engine.slug}.",
            headers={"Location": location},
        )
    return engine


PathEngine = Annotated[Engine, Depends(get_path_engine)]


def test_not_found(test_id: int) -> Problem:
    return Problem(HTTPStatus.NOT_FOUND, "test-not-found", f"There is no test {test_id}.")


def datagen_run_not_found(run_id: int) -> Problem:
    return Problem(
        HTTPStatus.NOT_FOUND, "datagen-run-not-found", f"There is no Datagen run {run_id}."
    )


async def _check_work(db: AsyncSession, work: WorkId) -> None:
    """Refuse work that doesn't exist."""
    if work.kind == WorkKind.TEST:
        if await db.get(Test, work.id) is None:
            raise test_not_found(work.id)
    elif await db.get(DatagenRun, work.id) is None:
        raise datagen_run_not_found(work.id)


def scheduling_forbidden(setting: SchedulingSetting, loc: list[str | int]) -> Problem:
    """Refuse a change to a test's or a layer's priority or throughput by someone who
    may not set it, located where the request gave it, so a form shows it beside the
    field: `priority-forbidden` or `throughput-forbidden`."""
    type_ = f"{setting}-forbidden"
    detail = f"Only approvers may set or change {setting}."
    return Problem(
        HTTPStatus.FORBIDDEN,
        type_,
        detail,
        errors=[ValidationIssue(loc=loc, msg=detail, type=type_)],
    )


def _named(work: Test | DatagenRun) -> tuple[str, str, str]:
    """How problems name a test or Datagen run: the start of their `type`, its noun, and
    which one it is."""
    if isinstance(work, DatagenRun):
        return "datagen-run", "run", f"Datagen run {work.id}"
    return "test", "test", f"test {work.id}"


def check_control(user: User, work: Test | DatagenRun) -> None:
    """Refuse someone who may not control the test or Datagen run."""
    if may_control(user, work):
        return
    prefix, noun, name = _named(work)
    raise Problem(
        HTTPStatus.FORBIDDEN,
        f"{prefix}-forbidden",
        f"Only the {noun}'s author or an approver may control {name}.",
    )


def _state_word(state: TestState) -> str:
    """The state as people read it: a pending test is Queued (GLOSSARY)."""
    return "queued" if state == TestState.PENDING else state.value


def check_state(work: Test | DatagenRun, allowed: frozenset[TestState]) -> None:
    """Refuse an action that only the `allowed` states take, unless the test or Datagen run
    is in one."""
    if work.state in allowed:
        return
    needed = " or ".join(_state_word(state) for state in TestState if state in allowed)
    prefix, noun, name = _named(work)
    raise Problem(
        HTTPStatus.CONFLICT,
        f"{prefix}-state-conflict",
        f"{name[0].upper()}{name[1:]} is {_state_word(work.state)}; "
        f"only a {needed} {noun} allows that.",
    )


type Events = ObjectReceiveStream[InstanceEvent]


@asynccontextmanager
async def _subscribe(
    request: Request, response: Response, services: Services, work: WorkId | None = None
) -> AsyncGenerator[Events]:
    """Admit and subscribe before sending headers, releasing the DB connection for
    the lifetime of the stream."""
    with ExitStack() as stack:
        async with services.database.session() as db:
            caller = await _authenticate(request, response, db, services)
            member = await _view_member(request, db, caller, opening_stream=True)
            if work is not None:
                await _check_work(db, work)
            credential = None
            if caller is not None:
                credential = (
                    session_key(services, request)
                    if caller.token is None
                    else caller.token.token_hash
                )
            try:
                events = stack.enter_context(
                    services.events.subscribe(work, credential, public=member is None)
                )
            except PublicStreamLimit as error:
                raise Problem(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    "public-stream-limit",
                    "The Public view has no free event streams. Poll the REST API instead.",
                ) from error
        yield events


async def subscribe_to_instance(
    request: Request, response: Response, services: ServicesDep
) -> AsyncIterator[Events]:
    """Every test's and Datagen run's events, from before the response starts until it ends,
    or the session or API token it was opened with does, or, for a visitor, the Public view
    closes."""
    async with _subscribe(request, response, services) as events:
        yield events


InstanceEvents = Annotated[Events, Depends(subscribe_to_instance)]


async def subscribe_to_test(
    test_id: int, request: Request, response: Response, services: ServicesDep
) -> AsyncIterator[Events]:
    """One test's events, from before the response starts, so the browser's refetch once
    the stream opens misses nothing. It ends as the instance's stream does."""
    async with _subscribe(request, response, services, WorkId(WorkKind.TEST, test_id)) as events:
        yield events


TestEvents = Annotated[Events, Depends(subscribe_to_test)]


async def subscribe_to_datagen_run(
    run_id: int, request: Request, response: Response, services: ServicesDep
) -> AsyncIterator[Events]:
    """One Datagen run's events, as `subscribe_to_test` gives a test's."""
    async with _subscribe(request, response, services, WorkId(WorkKind.DATAGEN, run_id)) as events:
        yield events


DatagenRunEvents = Annotated[Events, Depends(subscribe_to_datagen_run)]


async def _valid_worker_token(
    request: Request, db: AsyncSession, services: Services
) -> WorkerToken | None:
    """The live worker token the request's bearer credential names, if any."""
    scheme, _, secret = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not secret:
        return None
    return await db.scalar(
        # A token made while its member was being deactivated escaped revocation, so the
        # member must be active too.
        select(WorkerToken)
        .join(User, User.id == WorkerToken.user_id)
        .where(
            WorkerToken.token_hash == worker_token_hash(services, secret),
            WorkerToken.revoked_at.is_(None),
            User.status == UserStatus.ACTIVE,
        )
    )


async def get_worker_token(request: Request, db: Db, services: ServicesDep) -> WorkerToken:
    """The worker token a `/worker` call carries, once its protocol version is accepted.
    A worker refused for its protocol version is noted as needing an upgrade."""
    token = await _valid_worker_token(request, db, services)
    sent = request.headers.get(PROTOCOL_VERSION_HEADER, "")
    if sent != str(PROTOCOL_VERSION):
        if token is not None:
            worker_id = request.headers.get(WORKER_ID_HEADER, "")
            changed = await note_refused_protocol(db, services, token, worker_id, sent)
            if changed is not None:
                publish_worker(services, changed)
        raise Problem(
            HTTPStatus.UPGRADE_REQUIRED,
            ProblemType.UPGRADE_REQUIRED,
            f"This instance speaks worker protocol version {PROTOCOL_VERSION}.",
        )
    if token is None:
        raise Problem(
            HTTPStatus.UNAUTHORIZED,
            ProblemType.TOKEN_REVOKED,
            "This worker token is not valid. It may have been revoked.",
        )
    token.last_used_at = services.clock.now()
    return token


CurrentWorkerToken = Annotated[WorkerToken, Depends(get_worker_token)]


def get_worker_id(request: Request) -> uuid.UUID:
    try:
        return uuid.UUID(request.headers.get(WORKER_ID_HEADER, ""))
    except ValueError as error:
        raise Problem(
            HTTPStatus.BAD_REQUEST,
            ProblemType.WORKER_ID_MISSING,
            f"Send the worker's UUID in the {WORKER_ID_HEADER} header.",
        ) from error


WorkerId = Annotated[uuid.UUID, Depends(get_worker_id)]


async def get_worker(token: CurrentWorkerToken, worker_id: WorkerId, db: Db) -> Worker:
    """The worker making the call. It must have said hello with this token."""
    worker = await db.get(Worker, worker_id)
    if worker is None or worker.token_id != token.id:
        raise Problem(
            HTTPStatus.CONFLICT, ProblemType.HELLO_REQUIRED, "Send hello before anything else."
        )
    return worker


CurrentWorker = Annotated[Worker, Depends(get_worker)]


async def check_worker(request: Request, services: ServicesDep) -> None:
    """Check the call comes from a worker that said hello, as `CurrentWorker` does, but
    in a session of its own that ends before the reply is sent: a file download may
    take minutes, and must not hold a database connection all that time."""
    async with services.database.session() as db:
        token = await get_worker_token(request, db, services)
        await get_worker(token, get_worker_id(request), db)
        await db.commit()  # the token's last use
