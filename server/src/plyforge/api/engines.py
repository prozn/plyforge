"""Engines: registering a git repo and its default Build profile."""

import re
from http import HTTPStatus

from fastapi import APIRouter
from sqlalchemy import exists, func, select

from plyforge import models
from plyforge.api.deps import CurrentUser, Db, ServicesDep
from plyforge.api.schemas import (
    Engine,
    EngineCreate,
    EnginePage,
    PagingQuery,
    ResolvedRevision,
    RevisionQueryParams,
)
from plyforge.mirrors import MirrorError, repo_url_allowed
from plyforge.problems import RESPONSES, Problem
from plyforge.services import Services

router = APIRouter(prefix="/api/v1/engines", tags=["engines"], responses=RESPONSES)


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


async def find_engine(db: Db, slug: str) -> models.Engine:
    engine = await db.scalar(select(models.Engine).where(models.Engine.slug == slug))
    if engine is None:
        raise Problem(HTTPStatus.NOT_FOUND, "engine-not-found", f"No Engine is called {slug}.")
    return engine


async def pinned_sha(services: Services, engine: models.Engine, ref: str) -> str:
    try:
        sha = await services.mirrors.resolve(engine.id, ref)
    except MirrorError as error:
        raise Problem(
            HTTPStatus.BAD_GATEWAY,
            "repo-unreachable",
            f"The repository of {engine.name} could not be fetched: {error}",
        ) from error
    if sha is None:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            "revision-not-found",
            f"{engine.name} has no branch, tag or commit called {ref}.",
        )
    return sha


async def commit_bench(services: Services, engine: models.Engine, sha: str) -> int | None:
    try:
        return await services.mirrors.commit_bench(engine.id, sha)
    except MirrorError as error:
        raise Problem(
            HTTPStatus.BAD_GATEWAY,
            "repo-unreachable",
            f"The repository of {engine.name} could not be read: {error}",
        ) from error


@router.post("", status_code=HTTPStatus.CREATED)
async def create_engine(
    body: EngineCreate, user: CurrentUser, db: Db, services: ServicesDep
) -> Engine:
    """Register an Engine. The instance clones its repo as a bare mirror first."""
    if not repo_url_allowed(body.repo_url, allow_file=services.settings.allow_file_repos):
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            "repo-url-not-allowed",
            "Use an https, http, ssh or git URL for the repository.",
        )
    slug = slugify(body.name)
    if await db.scalar(select(exists().where(models.Engine.slug == slug))):
        raise Problem(HTTPStatus.CONFLICT, "engine-exists", f"An Engine called {slug} exists.")
    engine = models.Engine(
        slug=slug,
        name=body.name,
        repo_url=body.repo_url,
        default_base_ref=body.default_base_ref,
        reference_nps=body.reference_nps,
        created_by_id=user.id,
        created_at=services.clock.now(),
        build_profiles=[
            models.BuildProfile(
                name="default",
                is_default=True,
                build_dir=body.build_dir,
                check_bench=body.check_bench,
                compilers=[c.model_dump(mode="json") for c in body.compilers],
                cpu_flags=list(dict.fromkeys(body.cpu_flags)),
                oses=list(dict.fromkeys(body.oses)),
            )
        ],
    )
    db.add(engine)
    await db.flush()
    try:
        await services.mirrors.create(engine.id, body.repo_url)
    except MirrorError as error:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            "repo-unreachable",
            f"The repository could not be cloned: {error}",
        ) from error
    await db.commit()
    return Engine.model_validate(engine)


@router.get("")
async def list_engines(_: CurrentUser, db: Db, paging: PagingQuery) -> EnginePage:
    total = await db.scalar(select(func.count()).select_from(models.Engine)) or 0
    engines = await db.scalars(
        select(models.Engine)
        .order_by(func.lower(models.Engine.name))
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return EnginePage(
        items=[Engine.model_validate(e) for e in engines],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.get("/{slug}")
async def get_engine(slug: str, _: CurrentUser, db: Db) -> Engine:
    return Engine.model_validate(await find_engine(db, slug))


@router.get("/{slug}/revision")
async def resolve_revision(
    slug: str, query: RevisionQueryParams, _: CurrentUser, db: Db, services: ServicesDep
) -> ResolvedRevision:
    """Pin a branch, tag or commit to the commit it names now, with that commit's bench,
    as a test created now would."""
    engine = await find_engine(db, slug)
    sha = await pinned_sha(services, engine, query.ref)
    return ResolvedRevision(ref=query.ref, sha=sha, bench=await commit_bench(services, engine, sha))
