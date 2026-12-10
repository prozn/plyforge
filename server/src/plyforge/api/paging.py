"""Shared pagination for list endpoints."""

from collections.abc import Awaitable, Callable, Sequence
from typing import Protocol

from sqlalchemy import Result, Row, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from plyforge.api.schemas import Paging


class PageFactory[T, P](Protocol):
    def __call__(self, *, items: list[T], total: int, limit: int, offset: int) -> P: ...


async def _fetch[*RowTs](
    db: AsyncSession, query: Select[*RowTs], paging: Paging
) -> tuple[int, Result[*RowTs]]:
    total = await db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    result = await db.execute(query.limit(paging.limit).offset(paging.offset))
    return total, result


async def paged_entities[RowT, ItemT, PageT](
    db: AsyncSession,
    query: Select[RowT],
    paging: Paging,
    page: PageFactory[ItemT, PageT],
    to_items: Callable[[Sequence[RowT]], Awaitable[list[ItemT]]],
) -> PageT:
    """One page of a single-entity `query`, mapping the whole slice asynchronously."""
    total, result = await _fetch(db, query, paging)
    items = await to_items(result.scalars().all())
    return page(items=items, total=total, limit=paging.limit, offset=paging.offset)


async def paged[RowT, ItemT, PageT](
    db: AsyncSession,
    query: Select[RowT],
    paging: Paging,
    page: PageFactory[ItemT, PageT],
    to_item: Callable[[RowT], ItemT],
) -> PageT:
    """One page of a single-entity `query`, mapping each row with `to_item`."""

    async def _map(rows: Sequence[RowT]) -> list[ItemT]:
        return [to_item(row) for row in rows]

    return await paged_entities(db, query, paging, page, _map)


async def paged_tuples[*RowTs, ItemT, PageT](
    db: AsyncSession,
    query: Select[*RowTs],
    paging: Paging,
    page: PageFactory[ItemT, PageT],
    to_items: Callable[[Sequence[Row[*RowTs]]], Awaitable[list[ItemT]]],
) -> PageT:
    """One page of a multi-column `query`, mapping the deduplicated slice asynchronously."""
    total, result = await _fetch(db, query, paging)
    items = await to_items(result.unique().all())
    return page(items=items, total=total, limit=paging.limit, offset=paging.offset)
