import asyncio
import logging
import random
from asyncio import CancelledError, create_task, sleep as heartbeat_sleep
from contextlib import suppress
from datetime import timedelta
from uuid import uuid4

from pymongo import ReturnDocument
from pymongo.errors import PyMongoError

from app.core.logging import configure_logging
from app.core.settings import load_settings
from app.core.utils.datetime import now
from app.db.events import open_storage
from app.db.storage import Storage
from app.schemas.documents import ContentResult, Stage, Status
from app.services.pipeline import keywords, summarize

logger = logging.getLogger(__name__)
MAX_IDLE_POLL_SECONDS = 60


class Worker:
    def __init__(self, storage: Storage):
        self.storage = storage
        self.settings = storage.settings

    async def run_once(self) -> bool:
        timestamp = now()
        lease_token = uuid4().hex
        row = await self.storage.documents.find_one_and_update(
            {"available_at": {"$exists": True, "$lte": timestamp}},
            [{"$set": {
                "status": {"$cond": [{"$eq": ["$status", Status.QUEUED]},
                                     Status.PROCESSING, "$status"]},
                "lease_token": lease_token,
                "available_at": timestamp + timedelta(seconds=self.settings.worker_lease_seconds),
                "attempts": {"$add": ["$attempts", 1]},
                "updated_at": timestamp,
            }}],
            sort=[("available_at", 1), ("_id", 1)], hint="claimable",
            return_document=ReturnDocument.BEFORE,
        )

        if row is None:
            return False

        stage = Stage.PROCESSING if row["status"] == Status.QUEUED else Stage(row["status"])
        attempt = row["attempts"] + 1
        pickup_lag_ms = max(0, round((timestamp - row["available_at"]).total_seconds() * 1000))
        extra = {"document_id": str(row["_id"]), "version": row["content_version"],
                 "stage": stage, "attempt": attempt, "pickup_lag_ms": pickup_lag_ms}
        if row.get("lease_token"):
            logger.warning("stage_lease_expired", extra=extra)
        logger.info("stage_claimed", extra=extra)
        identity = {"_id": row["_id"], "content_version": row["content_version"],
                    "status": stage, "lease_token": lease_token}
        heartbeat = create_task(self._renew_lease(identity, extra))
        try:
            await self._execute_stage(row, identity, stage, attempt, extra)
        finally:
            heartbeat.cancel()
            with suppress(CancelledError):
                await heartbeat
        return True

    async def _renew_lease(self, identity: dict, extra: dict) -> None:
        lease = self.settings.worker_lease_seconds
        while True:
            await heartbeat_sleep(lease / 3)
            timestamp = now()
            try:
                renewal = await self.storage.documents.update_one(
                    {**identity, "available_at": {"$gt": timestamp}},
                    {"$max": {"available_at": timestamp + timedelta(seconds=lease)}},
                )
            except PyMongoError:
                logger.exception("stage_heartbeat_error", extra=extra)
                continue
            if not renewal.matched_count:
                return

    async def _execute_stage(
        self, row: dict, identity: dict, stage: Stage, attempt: int, extra: dict
    ) -> None:
        fields = {}
        unset = {"lease_token": ""}
        terminal = False
        result = None
        failure_code = None

        if attempt <= self.settings.stage_attempts:
            low, high = (10, 20) if stage == Stage.PROCESSING else (5, 15)
            await asyncio.sleep(random.uniform(low, high) * self.settings.simulation_time_scale)
        fields["updated_at"] = now()

        if attempt > self.settings.stage_attempts or random.random() < self.settings.failure_probability:
            failure_code = (
                "attempt_budget_exhausted"
                if attempt > self.settings.stage_attempts
                else "simulated_failure"
            )
            if attempt >= self.settings.stage_attempts:
                fields.update(
                    status=Status.FAILED, failure={"stage": stage, "code": failure_code}
                )
                terminal = True
            else:
                fields["available_at"] = now() + timedelta(seconds=2 ** (attempt - 1))
        elif stage == Stage.PROCESSING:
            fields.update(status=Status.ENRICHING, attempts=0, available_at=now(),
                          stage_one={"version": row["content_version"],
                                     "content_hash": row["content_hash"],
                                     "summary": summarize(row["content"])})
        else:
            intermediate = row.get("stage_one", {})
            if (intermediate.get("version"), intermediate.get("content_hash")) != (
                row["content_version"], row["content_hash"]
            ):
                failure_code = "invalid_stage_input"
                fields.update(status=Status.FAILED,
                              failure={"stage": stage, "code": failure_code})
            else:
                summary = intermediate["summary"]
                result = ContentResult(summary=summary, tags=keywords(summary))
                # Store reusable content output before committing the document result.
                # Even if the lease is superseded, this output represents the claimed hash.
                await self.storage.results.update_one(
                    {"_id": self.storage.cache_key(row["user_id"], row["content_hash"])},
                    {"$setOnInsert": {"result": result.model_dump()}}, upsert=True,
                )
                fields.update(status=Status.COMPLETED,
                              result={**result.model_dump(), "version": row["content_version"],
                                      "content_hash": row["content_hash"]})
                unset["stage_one"] = ""
            terminal = True

        if terminal:
            unset.update(active_slot="", available_at="")
        written = await self.storage.documents.update_one(
            {**identity, "available_at": {"$gt": now()}},
            {"$set": fields, "$unset": unset},
        )
        if not written.matched_count:
            logger.info("stage_claim_superseded", extra=extra)
            return

        extra["status"] = fields.get("status", stage)
        if failure_code is None:
            logger.info("stage_completed", extra=extra)
        else:
            extra["failure_code"] = failure_code
            if failure_code == "invalid_stage_input":
                logger.error("stage_input_version_mismatch", extra=extra)
            elif terminal:
                logger.error("stage_attempt_failed", extra=extra)
            else:
                extra["retry_at"] = fields["available_at"].isoformat()
                logger.warning("stage_attempt_failed", extra=extra)

        if result is not None:
            await self.storage.store_result(row["user_id"], row["content_hash"], result)
        if terminal:
            await self.storage.refresh_active_count(row["user_id"])

    async def run(self) -> None:
        initial_delay = min(self.settings.worker_poll_seconds, MAX_IDLE_POLL_SECONDS)
        idle_delay = initial_delay
        while True:
            try:
                if await self.run_once():
                    idle_delay = initial_delay
                    continue
            except PyMongoError:
                logger.exception("worker_storage_error")
                idle_delay = initial_delay
                await asyncio.sleep(initial_delay)
                continue
            await asyncio.sleep(idle_delay)
            idle_delay = min(idle_delay * 2, MAX_IDLE_POLL_SECONDS)


async def main() -> None:
    configure_logging()
    settings = load_settings()
    async with open_storage(settings) as storage:
        logger.info("worker_ready", extra={"concurrency": settings.worker_concurrency})
        try:
            async with asyncio.TaskGroup() as group:
                worker = Worker(storage)
                for _ in range(settings.worker_concurrency):
                    group.create_task(worker.run())
        finally:
            logger.info("worker_stopping")


if __name__ == "__main__":
    asyncio.run(main())
