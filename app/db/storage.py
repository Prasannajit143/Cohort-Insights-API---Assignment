import hashlib
import logging

from pymongo import AsyncMongoClient, IndexModel
from pymongo.errors import PyMongoError
from pydantic import ValidationError
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from app.core.settings.app import Settings
from app.schemas.documents import ContentResult

logger = logging.getLogger(__name__)
MAX_ACTIVE = 3


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


class Storage:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.mongo = AsyncMongoClient(
            settings.mongo_uri, tz_aware=True, serverSelectionTimeoutMS=2000
        )
        database = self.mongo[settings.mongo_db]
        self.documents = database.documents
        self.results = database.content_results
        self.redis = Redis.from_url(
            settings.redis_url, decode_responses=True,
            socket_connect_timeout=0.3, socket_timeout=0.3, retry=Retry(NoBackoff(), 0),
        )

    async def create_indexes(self) -> None:
        await self.documents.create_indexes([
            IndexModel([("user_id", 1), ("created_at", -1), ("_id", -1)],
                       name="user_newest"),
            IndexModel([("user_id", 1), ("status", 1), ("created_at", -1), ("_id", -1)],
                       name="user_status_newest"),
            IndexModel([("user_id", 1), ("content_hash", 1), ("status", 1)],
                       name="user_content_status"),
            IndexModel("client_doc_ref", name="external_ref", unique=True,
                       partialFilterExpression={"client_doc_ref": {"$exists": True}}),
            IndexModel([("user_id", 1), ("idempotency_key", 1)], name="submission_key",
                       unique=True, partialFilterExpression={"idempotency_key": {"$exists": True}}),
            IndexModel([("user_id", 1), ("active_slot", 1)], name="user_active_slot",
                       unique=True, partialFilterExpression={"active_slot": {"$exists": True}}),
            IndexModel([("available_at", 1), ("_id", 1)], name="claimable",
                       partialFilterExpression={"available_at": {"$exists": True}}),
        ])

    def active_key(self, user_id: str) -> str:
        return f"cohort:active:{self.settings.mongo_db}:{user_id}"

    async def slots(self, user_id: str) -> list[int]:
        try:
            count = await self.redis.get(self.active_key(user_id))
        except RedisError:
            logger.warning("active_count_read_unavailable", exc_info=True)
            count = None
        if count == str(MAX_ACTIVE):
            # A stale Redis snapshot may trigger a read but cannot reject work.
            cursor = self.documents.find(
                {"user_id": user_id, "active_slot": {"$exists": True}},
                {"_id": 0, "active_slot": 1},
            ).hint("user_active_slot").limit(MAX_ACTIVE)
            occupied = {row["active_slot"] async for row in cursor}
            return [slot for slot in range(MAX_ACTIVE) if slot not in occupied]
        return list(range(MAX_ACTIVE))

    async def refresh_active_count(self, user_id: str) -> None:
        try:
            count = await self.documents.count_documents(
                {"user_id": user_id, "active_slot": {"$exists": True}},
                hint="user_active_slot",
            )
            await self.redis.set(self.active_key(user_id), count, ex=self.settings.active_count_ttl)
        except (PyMongoError, RedisError):
            logger.warning("active_count_write_unavailable", exc_info=True)

    def cache_key(self, user_id: str, digest: str) -> str:
        return f"cohort:result:v1:{self.settings.mongo_db}:{user_id}:{digest}"

    async def store_result(self, user_id: str, digest: str, result: ContentResult) -> None:
        try:
            await self.redis.set(
                self.cache_key(user_id, digest), result.model_dump_json(),
                ex=self.settings.cache_ttl,
            )
        except RedisError:
            logger.warning("result_cache_write_unavailable", exc_info=True)

    async def cached_result(self, user_id: str, digest: str) -> ContentResult | None:
        try:
            raw = await self.redis.get(self.cache_key(user_id, digest))
            if raw is not None:
                return ContentResult.model_validate_json(raw)
        except (RedisError, ValidationError):
            logger.warning("result_cache_read_unavailable", exc_info=True)
        match = await self.results.find_one({"_id": self.cache_key(user_id, digest)})
        if match:
            result = ContentResult.model_validate(match["result"])
            logger.info("result_cache_mongodb_hit", extra={"dependency": "redis"})
            await self.store_result(user_id, digest, result)
            return result
        return None
