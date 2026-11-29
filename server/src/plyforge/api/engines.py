"""Engines: registering a git repo and its default Build profile."""

import re
from http import HTTPStatus

from fastapi import APIRouter
from sqlalchemy import exists, func, select

from plyforge import models
from plyforge.api.deps import CurrentUser, Db, ServicesDep
from plyforge.api.schemas import Engine, EngineCreate, EnginePage, PagingQuery
from plyforge.mirrors import MirrorError, repo_url_allowed
from plyforge.problems import RESPONSES, Problem

router = APIRouter(prefix="/api/v1/engines", tags=["engines"], responses=RESPONSES)


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


async def find_engine(db: Db, slug: str) -> models.Engine:
    engine = await db.scalar(select(models.Engine).where(models.Engine.slug == slug))
    if engine is None:
        raise Problem(HTTPStatus.NOT_FOUND, "engine-not-found", f"No Engine is called {slug}.")
    return engine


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
        created_by_id=user.id,
        created_at=services.clock.now(),
        build_profiles=[
            models.BuildProfile(name="default", is_default=True, build_dir=body.build_dir)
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
