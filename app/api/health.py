import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError
from redis.exceptions import RedisError

from app.core.routers.dependencies import DB

health_router = APIRouter(tags=["Health"])
logger = logging.getLogger(__name__)


@health_router.get("/health")
async def health(db: DB) -> JSONResponse:
    dependencies = {"mongodb": "ok", "redis": "ok"}
    try:
        await db.mongo.admin.command("ping")
    except PyMongoError:
        dependencies["mongodb"] = "unavailable"
        logger.warning(
            "health_check_failed", extra={"dependency": "mongodb"}, exc_info=True
        )
    try:
        await db.redis.ping()
    except RedisError:
        dependencies["redis"] = "unavailable"
        logger.warning(
            "health_check_failed", extra={"dependency": "redis"}, exc_info=True
        )
    healthy = all(value == "ok" for value in dependencies.values())
    return JSONResponse(dependencies, status_code=200 if healthy else 503)

