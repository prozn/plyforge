"""Receiving a file upload: the raw request body, capped as it streams, into a scratch
file of the store that will keep it."""

import contextlib
from http import HTTPStatus
from typing import TYPE_CHECKING

from plyforge.file_store import FileTooLarge, receive
from plyforge.problems import Problem

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from fastapi import Request
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.file_store import FileStore


@contextlib.asynccontextmanager
async def received(  # noqa: PLR0913  # the request, where it goes and how it is capped
    request: Request,
    db: AsyncSession,
    store: FileStore,
    cap: int,
    *,
    headroom: int = 0,
    too_large: str,
) -> AsyncGenerator[Path]:
    """The request's body, received into a scratch file of `store` for the block and
    removed afterwards.

    Enter it only once the caller is authorised, since that is when the body is read. It
    first releases `db`'s connection, since the body may take minutes to arrive; the
    block looks things up on a fresh one. A body over `cap`, plus `headroom` as
    `receive` allows it, is refused with 413 and the problem type `too_large`."""
    await db.commit()
    with store.scratch() as (raw, out):
        try:
            await receive(
                out,
                request.stream(),
                cap,
                request.headers.get("content-length"),
                headroom=headroom,
            )
        except FileTooLarge as error:
            raise Problem(HTTPStatus.CONTENT_TOO_LARGE, too_large, str(error)) from error
        yield raw
