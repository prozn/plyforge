"""What every start does once the schema is current."""

import logging
from typing import TYPE_CHECKING

from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert

from plyforge.models import InstanceState, Role, User, UserStatus
from plyforge.security import keyed_hash, new_secret, new_token

if TYPE_CHECKING:
    from plyforge.db import Database
    from plyforge.settings import Settings

logger = logging.getLogger(__name__)


async def bootstrap(database: Database, settings: Settings) -> bytes:
    """Create the instance's secrets on first start and offer first-admin setup.

    While no admin exists, every start replaces the setup token and prints a
    fresh one-time link. Returns the session secret.
    """
    async with database.session() as session:
        await session.execute(
            insert(InstanceState).values(id=1, session_secret=new_secret()).on_conflict_do_nothing()
        )
        state = (await session.execute(select(InstanceState).with_for_update())).scalar_one()
        has_admin = await session.scalar(
            select(exists().where(User.role == Role.ADMIN, User.status == UserStatus.ACTIVE))
        )
        if has_admin:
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
