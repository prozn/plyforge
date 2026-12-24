"""What every start does once the schema is current."""

import logging
from typing import TYPE_CHECKING

import anyio
from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert

from plyforge.models import InstanceSettings, InstanceState, Role, User, UserStatus
from plyforge.security import keyed_hash, new_secret, new_token
from plyforge.training_data_limits import default_cap_mb

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.db import Database
    from plyforge.settings import Settings

logger = logging.getLogger(__name__)


async def active_admin_exists(session: AsyncSession) -> bool:
    """Whether first-admin setup is over."""
    query = select(exists().where(User.role == Role.ADMIN, User.status == UserStatus.ACTIVE))
    return bool(await session.scalar(query))


async def bootstrap(database: Database, settings: Settings) -> bytes:
    """Create the instance's secrets on first start, set its Training data cap if it has
    none, and offer first-admin setup.

    While no admin exists, every start replaces the setup token and prints a
    fresh one-time link. Returns the session secret.
    """
    async with database.session() as session:
        await session.execute(
            insert(InstanceState).values(id=1, session_secret=new_secret()).on_conflict_do_nothing()
        )
        await session.execute(insert(InstanceSettings).values(id=1).on_conflict_do_nothing())
        instance_settings = await session.get_one(InstanceSettings, 1)
        if not instance_settings.training_data_cap_mb:
            instance_settings.training_data_cap_mb = await anyio.to_thread.run_sync(
                default_cap_mb, settings.data_dir
            )
        state = (await session.execute(select(InstanceState).with_for_update())).scalar_one()
        if await active_admin_exists(session):
            state.setup_token_hash = None
        else:
            token = new_token()
            state.setup_token_hash = keyed_hash(state.session_secret, token)
            logger.info(
                "No admin account exists yet. Open this one-time link to create one: "
                "%s/setup?token=%s",
                settings.public_url,
                token,
            )
        await session.commit()
        return state.session_secret
