"""Engines: their repos, forks and read credentials, Build profiles, Owners and archiving.

An Engine is found by its slug or by any slug it was renamed from; a route reached by
an old slug answers with a permanent redirect to the same route under the new one.
"""

import re
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING

from fastapi import APIRouter
from pydantic import JsonValue
from sqlalchemy import exists, func, or_, select

from plyforge import models, network_lifecycle
from plyforge.api.books import layer_book_issues
from plyforge.api.deps import (
    ENGINES_PREFIX,
    CurrentAuditor,
    CurrentCaller,
    CurrentUser,
    Db,
    PathEngine,
    ServicesDep,
    SessionAuditor,
    Viewer,
    require_session,
    scheduling_forbidden,
)
from plyforge.api.paging import paged_entities
from plyforge.api.schemas import (
    BuildProfile,
    BuildProfileCreate,
    BuildProfileUpdate,
    BuildSettings,
    CredentialSet,
    Engine,
    EngineCreate,
    EngineDefaultsView,
    EngineFiltersQuery,
    EnginePage,
    EngineTests,
    EngineUpdate,
    Fork,
    ForkSet,
    OwnerAdd,
    Preset,
    PresetCreate,
    PresetUpdate,
    ResolvedRevision,
    RevisionQueryParams,
)
from plyforge.audit import CREDENTIAL_SET, of_engine
from plyforge.credentials import credential_for, same_origin, verified_read_only
from plyforge.defaults import (
    INSTANCE_DEFAULTS,
    PRESET_SETTINGS,
    SCHEDULING_SETTINGS,
    SIDED_SETTINGS,
    TYPE_LABELS,
    PresetSettings,
    SidedSettings,
    engine_issues,
    layer_changes,
    names_profile,
    preset_from_overrides,
    preset_issues,
    with_profile_renamed,
)
from plyforge.mirrors import MirrorError, mirror_name, repo_url_allowed
from plyforge.permissions import may_edit_engine, may_reassign_owners, may_set_scheduling
from plyforge.problems import RESPONSES, Invalid, Problem, ValidationIssue, listed
from plyforge_protocol import MAX_BENCH

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.audit import Auditor
    from plyforge.services import Services

router = APIRouter(prefix=ENGINES_PREFIX, tags=["engines"], responses=RESPONSES)


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


@dataclass(frozen=True)
class RepoSource:
    """Where one side of a test fetches its commits: the Engine's repo or a fork."""

    mirror: str
    url: str
    credential: str | None
    # None for the Engine's own repo.
    fork: models.EngineFork | None = None


def canonical(engine: models.Engine) -> RepoSource:
    return RepoSource(
        mirror_name(engine.id), engine.repo_url, credential_for(engine, engine.repo_url)
    )


def fork_source(engine: models.Engine, fork: models.EngineFork) -> RepoSource:
    credential = credential_for(engine, fork.url)
    return RepoSource(mirror_name(engine.id, fork.user_id), fork.url, credential, fork)


def _unreachable(engine: models.Engine, source: RepoSource, error: MirrorError) -> Problem:
    whose = f"{source.fork.user.username}'s fork of" if source.fork else "the repository of"
    return Problem(
        HTTPStatus.BAD_GATEWAY,
        "repo-unreachable",
        f"{whose[0].upper()}{whose[1:]} {engine.name} could not be fetched: {error}",
    )


async def _resolve(
    services: Services, engine: models.Engine, source: RepoSource, ref: str
) -> str | None:
    try:
        return await services.mirrors.resolve(source.mirror, source.url, ref, source.credential)
    except MirrorError as error:
        raise _unreachable(engine, source, error) from error


async def pin_revision(
    services: Services, engine: models.Engine, ref: str, fork_of: models.User | None = None
) -> tuple[str, RepoSource]:
    """Pin `ref` to the commit it names now, and say where it came from: the fork of
    `fork_of`, if they saved one that has it, else the Engine's repo."""
    fork = None if fork_of is None else engine.fork_of(fork_of.id)
    if fork is not None:
        source = fork_source(engine, fork)
        if (sha := await _resolve(services, engine, source, ref)) is not None:
            return sha, source
    source = canonical(engine)
    if (sha := await _resolve(services, engine, source, ref)) is not None:
        return sha, source
    raise Problem(
        HTTPStatus.UNPROCESSABLE_CONTENT,
        "revision-not-found",
        f"{engine.name} has no branch, tag or commit called {ref}.",
    )


async def commit_bench(
    services: Services, engine: models.Engine, source: RepoSource, sha: str
) -> int | None:
    try:
        return await services.mirrors.commit_bench(source.mirror, sha)
    except MirrorError as error:
        raise _unreachable(engine, source, error) from error


async def checked_bench(  # noqa: PLR0913  # the commit, then how a problem names and places it
    services: Services,
    engine: models.Engine,
    source: RepoSource,
    sha: str,
    *,
    commit: str,
    loc: list[str | int],
) -> int:
    """The bench of the commit's `Bench:` line, which it must have when its Build profile
    checks benches and none was typed. A problem calls it `commit`, such as `The Dev
    commit`, and is located at `loc`, where a bench could have been typed."""
    bench = await commit_bench(services, engine, source, sha)
    if bench is None:
        type_ = "bench-missing"
        detail = f"{commit} {sha[:12]} has no Bench: line. Type its bench."
    elif bench > MAX_BENCH:
        type_ = "bench-out-of-range"
        detail = f"{commit} {sha[:12]} says Bench: {bench}, more than {MAX_BENCH}. Type its bench."
    else:
        return bench
    raise Problem(
        HTTPStatus.UNPROCESSABLE_CONTENT,
        type_,
        detail,
        errors=[ValidationIssue(loc=loc, msg=detail, type=type_)],
    )


def profile_named(engine: models.Engine, name: str | None) -> models.BuildProfile:
    """The Engine's Build profile called `name`, or its default one for None."""
    for profile in engine.build_profiles:
        if profile.name == name or (name is None and profile.is_default):
            return profile
    raise Problem(
        HTTPStatus.NOT_FOUND,
        "build-profile-not-found",
        f"{engine.name} has no Build profile called {name}.",
    )


def _forget_credential(engine: models.Engine) -> None:
    engine.credential = None
    engine.credential_set_at = None
    engine.credential_repo_url = None


def refuse_archived(engine: models.Engine) -> None:
    if engine.archived_at is not None:
        raise Problem(
            HTTPStatus.CONFLICT,
            "engine-archived",
            f"{engine.name} is archived. Unarchive it first.",
        )


def check_editor(user: models.User, engine: models.Engine) -> None:
    """Refuse unless `user` is one of the Engine's Owners, or an approver: for what an
    archived Engine allows, Unarchive and deleting a Network."""
    if not may_edit_engine(user, engine):
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "engine-forbidden",
            f"Only {engine.name}'s Owners and approvers may change it.",
        )


def check_editor_of_live_engine(user: models.User, engine: models.Engine) -> None:
    """Refuse unless `user` may edit the Engine and it isn't archived: every change but
    unarchiving it."""
    check_editor(user, engine)
    refuse_archived(engine)


def _check_repo_url(services: Services, url: str) -> None:
    if not repo_url_allowed(url, allow_file=services.settings.allow_file_repos):
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            "repo-url-not-allowed",
            "Use an https, http, ssh or git URL for the repository.",
        )


async def _check_credential(
    services: Services, repo_url: str, credential: str, *, confirmed: bool
) -> None:
    if confirmed or await verified_read_only(services.github, repo_url, credential):
        return
    raise Problem(
        HTTPStatus.UNPROCESSABLE_CONTENT,
        "credential-unverified",
        "This credential could not be verified as read-only, and workers receive it with "
        "their Batches. Confirm to save it anyway.",
    )


async def _sync(services: Services, source: RepoSource, what: str, *, fresh: bool) -> None:
    """Clone `source` afresh, or fetch it into its mirror, refusing what can't be read."""
    mirrors = services.mirrors
    try:
        if fresh:
            await mirrors.create(source.mirror, source.url, source.credential)
        else:
            await mirrors.fetch(source.mirror, source.url, source.credential)
    except MirrorError as error:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            "repo-unreachable",
            f"{what} could not be fetched: {error}",
        ) from error


async def _test_counts(db: Db, engine_ids: Iterable[int]) -> dict[int, EngineTests]:
    """How many tests each Engine has on its Dev side, by state, and its newest one."""
    test = models.Test
    rows = await db.execute(
        select(
            test.dev_engine_id,
            func.count().filter(test.state == models.TestState.RUNNING),
            func.count().filter(test.state == models.TestState.PENDING),
            func.count(),
            func.max(test.created_at),
        )
        .where(test.dev_engine_id.in_(list(engine_ids)))
        .group_by(test.dev_engine_id)
    )
    return {
        engine_id: EngineTests(running=running, queued=queued, total=total, last_created_at=last)
        for engine_id, running, queued, total, last in rows
    }


NO_TESTS = EngineTests(running=0, queued=0, total=0, last_created_at=None)


def _preset_view(preset: models.Preset) -> Preset:
    return Preset(name=preset.name, settings=PRESET_SETTINGS.validate_python(preset.settings))


def _view(engine: models.Engine, tests: EngineTests) -> Engine:
    return Engine(
        slug=engine.slug,
        name=engine.name,
        repo_url=engine.repo_url,
        default_base_ref=engine.default_base_ref,
        reference_nps=engine.reference_nps,
        build_profiles=[BuildProfile.model_validate(p) for p in engine.build_profiles],
        presets=[_preset_view(preset) for preset in engine.presets],
        owners=[owner.username for owner in engine.owners],
        forks=[Fork(username=f.user.username, url=f.url) for f in engine.forks],
        credential_set_at=engine.credential_set_at,
        archived_at=engine.archived_at,
        tests=tests,
        datagen_command=engine.datagen_command,
        datagen_extra_args=engine.datagen_extra_args,
        datagen_build_profile=_datagen_profile_name(engine),
    )


def _datagen_profile_name(engine: models.Engine) -> str | None:
    profile = engine.datagen_build_profile
    return None if profile is None else profile.name


async def engine_view(db: Db, engine: models.Engine) -> Engine:
    counts = await _test_counts(db, [engine.id])
    return _view(engine, counts.get(engine.id, NO_TESTS))


def _settings(engine: models.Engine) -> dict[str, JsonValue]:
    return {
        "name": engine.name,
        "slug": engine.slug,
        "repo_url": engine.repo_url,
        "default_base_ref": engine.default_base_ref,
        "reference_nps": engine.reference_nps,
        "datagen_command": engine.datagen_command,
        "datagen_extra_args": engine.datagen_extra_args,
        "datagen_build_profile": _datagen_profile_name(engine),
    }


def _profile_settings(profile: models.BuildProfile) -> dict[str, JsonValue]:
    return BuildProfile.model_validate(profile).model_dump(mode="json")


def _changes(before: dict[str, JsonValue], after: dict[str, JsonValue]) -> dict[str, JsonValue]:
    return {
        key: {"from": before[key], "to": value}
        for key, value in after.items()
        if before.get(key) != value
    }


async def _commit_view(db: Db, engine: models.Engine) -> Engine:
    await db.commit()
    await db.refresh(engine)
    return await engine_view(db, engine)


@router.post("", status_code=HTTPStatus.CREATED)
async def create_engine(
    body: EngineCreate,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
    caller: CurrentCaller,
) -> Engine:
    """Register an Engine, with its registering member as its first Owner. The instance
    clones its repo as a bare mirror first, with the read credential of a private repo."""
    _check_repo_url(services, body.repo_url)
    # Registering takes a write token, but setting a credential needs a session.
    if body.credential is not None:
        require_session(caller)
        await _check_credential(
            services, body.repo_url, body.credential, confirmed=body.confirm_unverified
        )
    slug = slugify(body.name)
    await _check_slug_free(db, slug)
    now = services.clock.now()
    engine = models.Engine(
        slug=slug,
        name=body.name,
        repo_url=body.repo_url,
        default_base_ref=body.default_base_ref,
        reference_nps=body.reference_nps,
        created_by=auditor.actor,
        created_at=now,
        credential=body.credential,
        credential_set_at=None if body.credential is None else now,
        credential_repo_url=None if body.credential is None else body.repo_url,
        datagen_extra_args="",
        ownerships=[models.EngineOwner(user=auditor.actor)],
        forks=[],
        defaults=[],
        presets=[],
    )
    # The body's `reference_nps` is the Engine's, which the default profile falls back to.
    default = models.BuildProfile(name="default", is_default=True, reference_nps=None)
    _apply_settings(default, body, BUILD_SETTINGS)
    engine.build_profiles = [default]
    db.add(engine)
    await db.flush()
    await _sync(services, canonical(engine), "The repository", fresh=True)
    view = _view(engine, NO_TESTS)
    details = view.model_dump(
        mode="json", include={"slug", "name", "repo_url", "default_base_ref", "reference_nps"}
    )
    details["build_profiles"] = [_profile_settings(p) for p in engine.build_profiles]
    if body.credential is not None:
        details["credential"] = CREDENTIAL_SET
    auditor.record(models.AuditAction.ENGINE_CREATED, of_engine(engine), details=details)
    await db.commit()
    return view


async def _check_slug_free(db: Db, slug: str, engine: models.Engine | None = None) -> None:
    """Refuse a slug another Engine has, now or from before a rename."""
    other = -1 if engine is None else engine.id
    current = select(models.Engine.id).where(models.Engine.slug == slug, models.Engine.id != other)
    former = select(models.EngineSlug.slug).where(
        models.EngineSlug.slug == slug, models.EngineSlug.engine_id != other
    )
    taken = await db.scalar(select(or_(current.exists(), former.exists())))
    if taken:
        raise Problem(HTTPStatus.CONFLICT, "engine-exists", f"An Engine called {slug} exists.")


@router.get("")
async def list_engines(viewer: Viewer, db: Db, filters: EngineFiltersQuery) -> EnginePage:
    """Engines by name. The test form lists only those not archived."""
    conditions = []
    if filters.archived is not None:
        archived = models.Engine.archived_at.is_not(None)
        conditions.append(archived if filters.archived else ~archived)

    async def _to_items(engines: Sequence[models.Engine]) -> list[Engine]:
        counts = await _test_counts(db, [e.id for e in engines])
        items = [_view(e, counts.get(e.id, NO_TESTS)) for e in engines]
        return [engine.public_view() for engine in items] if viewer is None else items

    return await paged_entities(
        db,
        select(models.Engine).where(*conditions).order_by(func.lower(models.Engine.name)),
        filters,
        EnginePage,
        _to_items,
    )


@router.get("/{slug}")
async def get_engine(viewer: Viewer, engine: PathEngine, db: Db) -> Engine:
    view = await engine_view(db, engine)
    return view.public_view() if viewer is None else view


@router.patch("/{slug}")
async def update_engine(
    engine: PathEngine,
    body: EngineUpdate,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
) -> Engine:
    """Rename an Engine, change its repo URL, default Base ref, Reference NPS or datagen
    settings. Its Owners and approvers may. A repo on another host drops the read
    credential, which is never sent to another host: set one for the new host afterwards."""
    check_editor_of_live_engine(auditor.actor, engine)
    before = _settings(engine)
    if body.repo_url is not None and body.repo_url != engine.repo_url:
        _check_repo_url(services, body.repo_url)
        if same_origin(body.repo_url, engine.repo_url) or engine.credential is None:
            credential = credential_for(engine, body.repo_url)
            source = RepoSource(mirror_name(engine.id), body.repo_url, credential)
            await _sync(services, source, "The repository", fresh=False)
        else:
            _forget_credential(engine)
            auditor.record(models.AuditAction.ENGINE_CREDENTIAL_REMOVED, of_engine(engine))
        engine.repo_url = body.repo_url
    if body.slug is not None and body.slug != engine.slug:
        await _rename(db, engine, body.slug)
    for field in ("name", "default_base_ref", "reference_nps", "datagen_extra_args"):
        if (value := getattr(body, field)) is not None:
            setattr(engine, field, value)
    if "datagen_command" in body.model_fields_set:
        engine.datagen_command = body.datagen_command
    if "datagen_build_profile" in body.model_fields_set:
        await _set_datagen_profile(db, engine, body.datagen_build_profile)
    if changes := _changes(before, _settings(engine)):
        auditor.record(models.AuditAction.ENGINE_EDITED, of_engine(engine), details=changes)
    return await _commit_view(db, engine)


def given_profile(engine: models.Engine, name: str, field: str) -> models.BuildProfile:
    """The Engine's Build profile called `name`, which the request's `field` gave."""
    if name not in engine.profile_names:
        msg = f"{engine.name} has no Build profile called {name}."
        raise Invalid([ValidationIssue(loc=["body", field], msg=msg, type="profile_not_found")])
    return profile_named(engine, name)


async def _set_datagen_profile(db: Db, engine: models.Engine, name: str | None) -> None:
    """Have the Engine's Datagen runs build its Build profile `name`, or for None its
    default one."""
    # Taking turns with other changes to its profiles, such as deleting this one.
    await _lock(db, engine)
    chosen = None if name is None else given_profile(engine, name, "datagen_build_profile")
    for profile in engine.build_profiles:
        profile.is_datagen_default = False
    # The old one must lose its flag before the new one gains it.
    await db.flush()
    if chosen is not None:
        chosen.is_datagen_default = True


async def _rename(db: Db, engine: models.Engine, slug: str) -> None:
    """Give the Engine a new slug, keeping the old one leading to it."""
    await _check_slug_free(db, slug, engine)
    reused = await db.get(models.EngineSlug, slug)
    if reused is not None:
        await db.delete(reused)
    db.add(models.EngineSlug(slug=engine.slug, engine_id=engine.id))
    engine.slug = slug


async def _set_archived(
    engine: models.Engine, db: Db, services: Services, auditor: Auditor, *, archive: bool
) -> Engine:
    check_editor(auditor.actor, engine)
    if (engine.archived_at is not None) != archive:
        engine.archived_at = services.clock.now() if archive else None
        action = (
            models.AuditAction.ENGINE_ARCHIVED if archive else models.AuditAction.ENGINE_UNARCHIVED
        )
        auditor.record(action, of_engine(engine))
    return await _commit_view(db, engine)


@router.post("/{slug}/archive")
async def archive_engine(
    engine: PathEngine, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> Engine:
    """Archive an Engine: it leaves the test form and becomes read-only, while its tests
    keep pointing at it. Engines are never deleted."""
    return await _set_archived(engine, db, services, auditor, archive=True)


@router.post("/{slug}/unarchive")
async def unarchive_engine(
    engine: PathEngine, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> Engine:
    return await _set_archived(engine, db, services, auditor, archive=False)


@router.put("/{slug}/credential")
async def set_credential(
    engine: PathEngine,
    body: CredentialSet,
    db: Db,
    services: ServicesDep,
    auditor: SessionAuditor,
) -> Engine:
    """Set or replace a private repo's read credential, which workers receive with their
    Batches. It must be verified read-only, or confirmed. The instance fetches the repo
    with it first. It can never be read back, and no API token may set it."""
    check_editor_of_live_engine(auditor.actor, engine)
    await _check_credential(
        services, engine.repo_url, body.credential, confirmed=body.confirm_unverified
    )
    source = RepoSource(mirror_name(engine.id), engine.repo_url, body.credential)
    await _sync(services, source, "The repository, with this credential,", fresh=False)
    engine.credential = body.credential
    engine.credential_set_at = services.clock.now()
    # The URL it was checked and fetched against; a move committed meanwhile can't
    # carry it to another host.
    engine.credential_repo_url = source.url
    auditor.record(
        models.AuditAction.ENGINE_CREDENTIAL_SET,
        of_engine(engine),
        details={"credential": CREDENTIAL_SET},
    )
    return await _commit_view(db, engine)


@router.delete("/{slug}/credential")
async def remove_credential(engine: PathEngine, db: Db, auditor: SessionAuditor) -> Engine:
    """Forget the read credential, as for a repo that became public."""
    check_editor_of_live_engine(auditor.actor, engine)
    if engine.credential is not None:
        _forget_credential(engine)
        auditor.record(models.AuditAction.ENGINE_CREDENTIAL_REMOVED, of_engine(engine))
    return await _commit_view(db, engine)


@router.put("/{slug}/fork")
async def set_fork(
    engine: PathEngine,
    body: ForkSet,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
) -> Engine:
    """Save the signed-in member's fork of the Engine's repo, which their Dev Revisions
    then come from. Any member may save one per Engine."""
    refuse_archived(engine)
    _check_repo_url(services, body.url)
    user = auditor.actor
    fork = engine.fork_of(user.id)
    if fork is None:
        fork = models.EngineFork(user=user, user_id=user.id, url=body.url)
        engine.forks.append(fork)
    previous = fork.url if fork.id is not None else None
    fork.url = body.url
    await _sync(services, fork_source(engine, fork), "The fork", fresh=True)
    if previous != body.url:
        auditor.record(
            models.AuditAction.ENGINE_FORK_SET,
            of_engine(engine),
            details={"fork": {"from": previous, "to": body.url}},
        )
    return await _commit_view(db, engine)


@router.delete("/{slug}/fork")
async def remove_fork(
    engine: PathEngine, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> Engine:
    """Forget the signed-in member's fork; their Dev Revisions come from the Engine's repo."""
    refuse_archived(engine)
    fork = engine.fork_of(auditor.actor.id)
    if fork is not None:
        engine.forks.remove(fork)
        await services.mirrors.remove(mirror_name(engine.id, auditor.actor.id))
        auditor.record(
            models.AuditAction.ENGINE_FORK_REMOVED,
            of_engine(engine),
            details={"fork": {"from": fork.url, "to": None}},
        )
    return await _commit_view(db, engine)


@router.post("/{slug}/owners")
async def add_owner(engine: PathEngine, body: OwnerAdd, db: Db, auditor: CurrentAuditor) -> Engine:
    """Make a member a co-owner. The Engine's Owners and approvers may."""
    check_editor_of_live_engine(auditor.actor, engine)
    user = await db.scalar(
        select(models.User).where(func.lower(models.User.username) == body.username.lower())
    )
    if user is None or user.status != models.UserStatus.ACTIVE:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            "user-not-found",
            f"No active member is called {body.username}.",
        )
    if user.id not in engine.owner_ids:
        engine.ownerships.append(models.EngineOwner(user=user, user_id=user.id))
        auditor.record(
            models.AuditAction.ENGINE_OWNER_ADDED,
            of_engine(engine),
            details={"owner": user.username},
        )
    return await _commit_view(db, engine)


@router.delete("/{slug}/owners/{username}")
async def remove_owner(
    engine: PathEngine, username: str, db: Db, auditor: CurrentAuditor
) -> Engine:
    """Stop a member owning the Engine. An Owner may step down; approvers may remove
    anyone. The Engine keeps at least one Owner."""
    refuse_archived(engine)
    ownership = next(
        (o for o in engine.ownerships if o.user.username.lower() == username.lower()), None
    )
    if ownership is None:
        raise Problem(
            HTTPStatus.NOT_FOUND, "owner-not-found", f"{username} doesn't own {engine.name}."
        )
    if ownership.user_id != auditor.actor.id and not may_reassign_owners(auditor.actor):
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "engine-forbidden",
            "Only approvers may remove another Owner.",
        )
    if len(engine.ownerships) == 1:
        raise Problem(
            HTTPStatus.CONFLICT,
            "last-owner",
            f"{engine.name} needs an Owner. Add another before removing {username}.",
        )
    engine.ownerships.remove(ownership)
    auditor.record(
        models.AuditAction.ENGINE_OWNER_REMOVED,
        of_engine(engine),
        details={"owner": ownership.user.username},
    )
    return await _commit_view(db, engine)


def _profile_exists(engine: models.Engine, name: str) -> Problem:
    return Problem(
        HTTPStatus.CONFLICT,
        "build-profile-exists",
        f"{engine.name} already has a Build profile called {name}.",
    )


# The settings of `BuildSettings`, which a Build profile stores as the API takes them,
# apart from the forms `_apply_settings` gives them.
BUILD_SETTINGS = (
    "build_dir",
    "make_targets",
    "make_variables",
    "network_make_variable",
    "check_bench",
    "compilers",
    "cpu_flags",
    "oses",
)
# The settings whose null, given, is a setting rather than "leave it as it is".
NULLABLE_SETTINGS = frozenset({"reference_nps", "network_make_variable"})


def _apply_settings(
    profile: models.BuildProfile,
    body: BuildSettings | BuildProfileUpdate,
    fields: Iterable[str],
) -> None:
    """Copy `fields` of `body` onto `profile` in the forms it stores: compilers as JSON,
    each CPU flag and operating system once. Refuses make variables that set the
    profile's network make variable, if this changes either."""
    before = (profile.make_variables, profile.network_make_variable)
    for field in fields:
        value = getattr(body, field)
        if field == "compilers":
            value = [compiler.model_dump(mode="json") for compiler in value]
        elif field in {"cpu_flags", "oses"}:
            value = list(dict.fromkeys(value))
        setattr(profile, field, value)
    if (profile.make_variables, profile.network_make_variable) != before:
        _refuse_network_variable_in_make_variables(profile)


def _refuse_network_variable_in_make_variables(profile: models.BuildProfile) -> None:
    """The worker sets the profile's network make variable to the Network's path, so its
    make variables may not set it too. Checked only when a change touches either, so a
    profile saved before this rule still takes other edits."""
    variable = profile.network_make_variable
    if any(assignment.partition("=")[0] == variable for assignment in profile.make_variables):
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            "network-make-variable-in-make-variables",
            f"The worker sets {variable} to the Network's path, so make variables may "
            "not set it too.",
        )


async def _make_default(
    db: Db, engine: models.Engine, profile: models.BuildProfile
) -> dict[str, JsonValue]:
    """Make `profile` the default, in place of the current one; returns the change, for
    the audit log, from the old default's name to the new one's."""
    previous = None
    for other in engine.build_profiles:
        if other is not profile and other.is_default:
            other.is_default = False
            previous = other.name
    # The old default must lose its flag before the new one gains it.
    await db.flush()
    profile.is_default = True
    return {"default_profile": {"from": previous, "to": profile.name}}


async def _lock(db: Db, engine: models.Engine) -> None:
    """Lock the Engine's row and reload it, with its Build profiles, defaults and
    Presets, for a change that checks them before it writes: scheduling kept as it was,
    or a profile no defaults or Preset name. Concurrent such changes then take turns,
    each checking what the last one committed."""
    await db.execute(
        select(models.Engine)
        .where(models.Engine.id == engine.id)
        .with_for_update(of=models.Engine)
        .execution_options(populate_existing=True)
    )


def _layers_naming(
    engine: models.Engine, name: str
) -> list[tuple[str, models.EngineDefaults | models.Preset]]:
    """The Engine's defaults and Presets that name its Build profile `name`, by label:
    `SPRT defaults`, `Preset LTC`."""
    rows: list[tuple[str, models.EngineDefaults | models.Preset]] = [
        (f"{TYPE_LABELS[row.type]} defaults", row) for row in engine.defaults
    ]
    rows += [(f"Preset {preset.name}", preset) for preset in engine.presets]
    return [(label, row) for label, row in rows if names_profile(row.settings, name)]


@router.post("/{slug}/profiles", status_code=HTTPStatus.CREATED)
async def create_build_profile(
    engine: PathEngine, body: BuildProfileCreate, db: Db, auditor: CurrentAuditor
) -> Engine:
    """Add a Build profile, such as a tuning build. The Engine's Owners and approvers may."""
    check_editor_of_live_engine(auditor.actor, engine)
    if any(p.name == body.name for p in engine.build_profiles):
        raise _profile_exists(engine, body.name)
    profile = models.BuildProfile(name=body.name, is_default=False)
    _apply_settings(profile, body, (*BUILD_SETTINGS, "reference_nps"))
    engine.build_profiles.append(profile)
    await db.flush()
    moved = await _make_default(db, engine, profile) if body.is_default else {}
    auditor.record(
        models.AuditAction.BUILD_PROFILE_CREATED,
        of_engine(engine),
        details={**_profile_settings(profile), **moved},
    )
    return await _commit_view(db, engine)


@router.patch("/{slug}/profiles/{name}")
async def update_build_profile(
    engine: PathEngine,
    name: str,
    body: BuildProfileUpdate,
    db: Db,
    auditor: CurrentAuditor,
) -> Engine:
    """Change a Build profile. Tests already created keep building as they did when
    they were created; the change applies to tests created from now on."""
    check_editor_of_live_engine(auditor.actor, engine)
    await _lock(db, engine)
    profile = profile_named(engine, name)
    before = _profile_settings(profile)
    renamed_in: dict[str, JsonValue] = {}
    if body.name is not None and body.name != profile.name:
        if any(p.name == body.name for p in engine.build_profiles):
            raise _profile_exists(engine, body.name)
        # Defaults and Presets name it, so they follow it to its new name.
        for label, row in _layers_naming(engine, profile.name):
            renamed = with_profile_renamed(row.settings, profile.name, body.name)
            renamed_in[label] = layer_changes(row.settings, renamed)
            row.settings = renamed
        profile.name = body.name
    # Those left out stay; a null Reference NPS, given, falls back to the Engine's, and a
    # null network make variable, given, means none.
    given = [
        field
        for field in (*BUILD_SETTINGS, "reference_nps")
        if field in body.model_fields_set
        and (field in NULLABLE_SETTINGS or getattr(body, field) is not None)
    ]
    _apply_settings(profile, body, given)
    moved = {}
    if body.is_default and not profile.is_default:
        moved = await _make_default(db, engine, profile)
    changes = _changes(before, _profile_settings(profile))
    # A moved default reads as which profile it moved from, not this one's flag.
    changes.pop("is_default", None)
    if changes or moved:
        auditor.record(
            models.AuditAction.BUILD_PROFILE_EDITED,
            of_engine(engine),
            details={
                "profile": before["name"],
                **changes,
                **moved,
                **({"renamed_in": renamed_in} if renamed_in else {}),
            },
        )
    return await _commit_view(db, engine)


@router.delete("/{slug}/profiles/{name}")
async def delete_build_profile(
    engine: PathEngine, name: str, db: Db, auditor: CurrentAuditor
) -> Engine:
    """Delete a Build profile no test or Datagen run uses. The default profile stays."""
    check_editor_of_live_engine(auditor.actor, engine)
    await _lock(db, engine)
    profile = profile_named(engine, name)
    if profile.is_default:
        raise Problem(
            HTTPStatus.CONFLICT,
            "build-profile-default",
            f"{name} is {engine.name}'s default Build profile. Make another the default first.",
        )
    tests = exists().where(
        or_(models.Test.dev_profile_id == profile.id, models.Test.base_profile_id == profile.id)
    )
    runs = exists().where(models.DatagenRun.profile_id == profile.id)
    for what, used in (("Tests", tests), ("Datagen runs", runs)):
        if await db.scalar(select(used)):
            raise Problem(
                HTTPStatus.CONFLICT,
                "build-profile-in-use",
                f"{what} were built with {name}, so it stays.",
            )
    if profile.is_datagen_default:
        raise Problem(
            HTTPStatus.CONFLICT,
            "build-profile-in-use",
            f"{engine.name}'s Datagen runs build {name} by default, so it stays. Choose "
            "another for them first.",
        )
    if naming := [label for label, _ in _layers_naming(engine, name)]:
        verb = "names" if len(naming) == 1 else "name"
        raise Problem(
            HTTPStatus.CONFLICT,
            "build-profile-in-use",
            f"The {listed(naming)} {verb} {name}, so it stays. Change them first.",
        )
    engine.build_profiles.remove(profile)
    auditor.record(
        models.AuditAction.BUILD_PROFILE_DELETED,
        of_engine(engine),
        details={"profile": name},
    )
    return await _commit_view(db, engine)


def _check_scheduling_kept(
    user: models.User,
    before: Mapping[str, JsonValue],
    after: Mapping[str, JsonValue],
    at: tuple[str, ...],
) -> None:
    """A default priority or throughput is an approver's call, as a test's is: others
    may change the rest of a layer, keeping each, or its absence, as it is. `at` is
    where the request gave the layer's settings."""
    if may_set_scheduling(user):
        return
    for setting in SCHEDULING_SETTINGS:
        kept = before.get(setting) == after.get(setting) and (
            (setting in before) == (setting in after)
        )
        if not kept:
            raise scheduling_forbidden(setting, [*at, setting])


@router.get("/{slug}/defaults/{test_type}")
async def get_engine_defaults(
    test_type: models.TestType, _: Viewer, engine: PathEngine
) -> SidedSettings:
    """The Engine's test defaults for a test type. Its test-wide values apply to tests
    with it on Dev; its `dev` and `base` values to the side it plays. A setting left out
    passes the instance's default through."""
    return _engine_defaults(engine, test_type)


def _engine_defaults(engine: models.Engine, test_type: models.TestType) -> SidedSettings:
    row = engine.defaults_for(test_type)
    return SIDED_SETTINGS.validate_python({} if row is None else row.settings)


@router.get("/{slug}/defaults/{test_type}/view")
async def get_engine_defaults_view(
    test_type: models.TestType, _: Viewer, engine: PathEngine, db: Db
) -> EngineDefaultsView:
    """The defaults shown on this Engine's page, including inherited test defaults."""
    instance = await db.get_one(models.InstanceDefaults, test_type)
    return EngineDefaultsView(
        settings=_engine_defaults(engine, test_type),
        inherited=INSTANCE_DEFAULTS.validate_python(instance.settings),
    )


@router.put("/{slug}/defaults/{test_type}")
async def set_engine_defaults(  # noqa: PLR0913  # the request and its dependencies
    *,
    engine: PathEngine,
    test_type: models.TestType,
    body: SidedSettings,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
) -> SidedSettings:
    """Replace the Engine's test defaults for a test type. Its Owners and approvers may;
    a default priority or throughput is an approver's. Tests already created keep their
    settings."""
    check_editor_of_live_engine(auditor.actor, engine)
    await _lock(db, engine)
    after: dict[str, JsonValue] = SIDED_SETTINGS.dump_python(body, mode="json")
    issues = engine_issues(test_type, body, engine.profile_names)
    issues += await layer_book_issues(db, services.books, after, ("body",))
    if issues:
        raise Invalid(issues)
    row = engine.defaults_for(test_type)
    if row is None:
        row = models.EngineDefaults(type=test_type, settings={})
        engine.defaults.append(row)
    before = row.settings
    _check_scheduling_kept(auditor.actor, before, after, ("body",))
    row.settings = after
    if changed := layer_changes(before, after):
        auditor.record(
            models.AuditAction.ENGINE_DEFAULTS_CHANGED,
            of_engine(engine),
            details={"type": test_type.value, **changed},
        )
    await db.commit()
    return body


def _preset_named(engine: models.Engine, name: str) -> models.Preset:
    preset = engine.preset_named(name)
    if preset is None:
        raise Problem(
            HTTPStatus.NOT_FOUND, "preset-not-found", f"{engine.name} has no Preset called {name}."
        )
    return preset


def _check_preset_name_free(engine: models.Engine, name: str) -> None:
    if engine.preset_named(name) is not None:
        raise Problem(
            HTTPStatus.CONFLICT,
            "preset-exists",
            f"{engine.name} already has a Preset called {name}.",
        )


async def _checked_preset_settings(  # noqa: PLR0913  # the Preset and what checks it
    *,
    db: AsyncSession,
    services: Services,
    user: models.User,
    engine: models.Engine,
    settings: PresetSettings,
    field: str,
    before: Mapping[str, JsonValue],
) -> dict[str, JsonValue]:
    """A Preset's settings as stored, once its Build profile is the Engine's, its Book
    is live, its Network is a live one of the Engine's and anyone but an approver keeps
    the priority and throughput it had (`before`)."""
    stored: dict[str, JsonValue] = PRESET_SETTINGS.dump_python(settings, mode="json")
    issues = preset_issues(settings, engine.profile_names, ("body", field))
    issues += await layer_book_issues(db, services.books, stored, ("body", field))
    network = stored.get("network")
    issues += await network_lifecycle.live_network_issues(
        db,
        services.networks,
        engine,
        network if isinstance(network, str) else None,
        ("body", field, "network"),
    )
    if issues:
        raise Invalid(issues)
    _check_scheduling_kept(user, before, stored, ("body", field))
    return stored


@router.post("/{slug}/presets", status_code=HTTPStatus.CREATED)
async def create_preset(
    engine: PathEngine, body: PresetCreate, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> Engine:
    """Add a Preset, from its settings or from a test draft's Overrides ("Save as
    Preset"). The Engine's Owners and approvers may; a priority or throughput is an
    approver's."""
    check_editor_of_live_engine(auditor.actor, engine)
    await _lock(db, engine)
    _check_preset_name_free(engine, body.name)
    if body.overrides is not None:
        networks, _ = await network_lifecycle.network_refs(db, services.networks, engine.id)
        settings, field = preset_from_overrides(body.overrides, networks), "overrides"
    else:
        settings, field = body.settings or PresetSettings(), "settings"
    stored = await _checked_preset_settings(
        db=db,
        services=services,
        user=auditor.actor,
        engine=engine,
        settings=settings,
        field=field,
        before={},
    )
    engine.presets.append(models.Preset(name=body.name, settings=stored))
    auditor.record(
        models.AuditAction.PRESET_CREATED,
        of_engine(engine),
        details={"preset": body.name, **layer_changes({}, stored)},
    )
    return await _commit_view(db, engine)


@router.patch("/{slug}/presets/{name}")
async def update_preset(  # noqa: PLR0913  # the request and its dependencies
    *,
    engine: PathEngine,
    name: str,
    body: PresetUpdate,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
) -> Engine:
    """Rename a Preset or replace its settings. Tests already created keep theirs."""
    check_editor_of_live_engine(auditor.actor, engine)
    await _lock(db, engine)
    preset = _preset_named(engine, name)
    details: dict[str, JsonValue] = {}
    if body.name is not None and body.name != preset.name:
        _check_preset_name_free(engine, body.name)
        details["name"] = {"from": preset.name, "to": body.name}
        preset.name = body.name
    if body.settings is not None:
        stored = await _checked_preset_settings(
            db=db,
            services=services,
            user=auditor.actor,
            engine=engine,
            settings=body.settings,
            field="settings",
            before=preset.settings,
        )
        details.update(layer_changes(preset.settings, stored))
        preset.settings = stored
    if details:
        auditor.record(
            models.AuditAction.PRESET_EDITED,
            of_engine(engine),
            details={"preset": name, **details},
        )
    return await _commit_view(db, engine)


@router.delete("/{slug}/presets/{name}")
async def delete_preset(engine: PathEngine, name: str, db: Db, auditor: CurrentAuditor) -> Engine:
    """Delete a Preset. Tests created with it keep their settings and its name."""
    check_editor_of_live_engine(auditor.actor, engine)
    await _lock(db, engine)
    engine.presets.remove(_preset_named(engine, name))
    auditor.record(models.AuditAction.PRESET_DELETED, of_engine(engine), details={"preset": name})
    return await _commit_view(db, engine)


@router.get("/{slug}/revision")
async def resolve_revision(
    user: CurrentUser,
    engine: PathEngine,
    query: RevisionQueryParams,
    db: Db,
    services: ServicesDep,
) -> ResolvedRevision:
    """Pin a branch, tag or commit to the commit it names now, with that commit's bench,
    as a test created now would: as one of the caller's Dev Revisions with `fork`."""
    await db.commit()  # hold no connection during the fetch, which may take minutes
    sha, source = await pin_revision(services, engine, query.ref, user if query.fork else None)
    return ResolvedRevision(
        ref=query.ref,
        sha=sha,
        bench=await commit_bench(services, engine, source, sha),
        from_fork=source.fork is not None,
    )
