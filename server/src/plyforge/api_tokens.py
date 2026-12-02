"""API tokens: the secrets members script the instance with on `/api/v1`."""

from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select

from plyforge.models import ApiToken, User, UserStatus
from plyforge.security import keyed_hash, new_token

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.services import Services

# Worker tokens are prefixed `plfw_`, so neither kind passes for the other.
API_TOKEN_PREFIX = "plf_"  # noqa: S105  # a prefix, not a secret
# A token's last use is written once this long has passed since the one recorded, so a
# script calling every second doesn't write on every call.
LAST_USED_PRECISION = timedelta(minutes=1)


def new_api_token() -> str:
    return API_TOKEN_PREFIX + new_token()


def api_token_hash(services: Services, token: str) -> bytes:
    return keyed_hash(services.session_secret, token)


async def use_api_token(
    db: AsyncSession, services: Services, secret: str
) -> tuple[ApiToken, User] | None:
    """The live API token `secret` is and the account it acts for, recording that it
    was used just now, to the minute."""
    if not secret.startswith(API_TOKEN_PREFIX):
        return None
    row = (
        await db.execute(
            select(ApiToken, User)
            .join(User, User.id == ApiToken.user_id)
            .where(
                ApiToken.token_hash == api_token_hash(services, secret),
                ApiToken.revoked_at.is_(None),
                # A token made while its member was being deactivated escaped
                # revocation, so the member must not be deactivated.
                User.status != UserStatus.DEACTIVATED,
            )
        )
    ).one_or_none()
    if row is None:
        return None
    token, user = row
    now = services.clock.now()
    if token.expires_at is not None and token.expires_at <= now:
        return None
    if token.last_used_at is None or now - token.last_used_at >= LAST_USED_PRECISION:
        token.last_used_at = now
        await db.commit()
    return token, user
