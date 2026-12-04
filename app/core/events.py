import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.logging import configure_logging
from app.db.events import open_storage

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    settings = application.state.settings
    if settings.cors_origins or settings.cors_origin_regex:
        logger.info("cors_enabled")
    if settings.force_https:
        logger.info("https_redirect_enabled")
    else:
        logger.warning("https_redirect_disabled")
    if "*" in settings.allowed_hosts:
        logger.warning("trusted_hosts_unrestricted")
    else:
        logger.info("trusted_hosts_enabled")

    async with open_storage(settings) as storage:
        application.state.storage = storage
        logger.info("api_ready")
        yield
    logger.info("api_stopped")
