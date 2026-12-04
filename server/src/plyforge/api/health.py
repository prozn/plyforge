"""The health check the container runtime polls."""

from fastapi import APIRouter

from plyforge.api.deps import ServicesDep

router = APIRouter()


@router.get("/healthz", include_in_schema=False)
async def healthz(services: ServicesDep) -> dict[str, str]:
    await services.database.ping()
    return {"status": "ok"}
