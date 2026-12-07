"""The Leaderboard: every member's contribution, most games over 30 days first."""

from fastapi import APIRouter

from plyforge.api.deps import CurrentUser, Db, ServicesDep
from plyforge.api.schemas import LeaderboardFiltersQuery, LeaderboardPage
from plyforge.api.user_views import leaderboard
from plyforge.problems import RESPONSES

router = APIRouter(prefix="/api/v1/leaderboard", tags=["users"], responses=RESPONSES)


@router.get("")
async def list_leaderboard(
    _: CurrentUser, db: Db, services: ServicesDep, filters: LeaderboardFiltersQuery
) -> LeaderboardPage:
    """Members by the games their workers finished over the last 30 days, with what
    they made. Deactivated members only with `deactivated`."""
    return await leaderboard(db, filters, services.clock.now())
