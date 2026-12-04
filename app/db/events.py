import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from pymongo.errors import PyMongoError

from app.core.settings.app import Settings
from app.db.storage import Storage

logger = logging.getLogger(__name__)


@asynccontextmanager
async def open_storage(settings: Settings) -> AsyncIterator[Storage]:
    storage = Storage(settings)
    try:
        try:
            await storage.create_indexes()
        except PyMongoError:
            logger.exception("storage_index_setup_failed", extra={"dependency": "mongodb"})
            raise
        yield storage
    finally:
        try:
            await storage.redis.aclose()
        finally:
            await storage.mongo.close()
