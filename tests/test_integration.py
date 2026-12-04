
import asyncio
import os
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from bson import ObjectId
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError

from app import worker as worker_module
from app.core.settings.app import Settings
from app.core.utils.datetime import now
from app.db.storage import content_hash
from app.main import create_app
from app.worker import Worker

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.getenv("RUN_INTEGRATION") != "1", reason="Requires MongoDB and Redis"),
]

ALICE_ID = "8b36ec52-4848-4cf3-8cf0-623b020bc885"
BOB_ID = "0994c143-1007-4e0a-a0a2-0c73fceb3c73"



@pytest.fixture
async def service():
    settings = Settings(mongo_db=f"test_cohort_{uuid4().hex}", simulation_time_scale=0,
                        failure_probability=0, stage_attempts=2, partner_api_key="integration-partner-key")
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        storage = app.state.storage
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                yield client, storage, Worker(storage)
        finally:
            await storage.mongo.drop_database(settings.mongo_db)
            async for key in storage.redis.scan_iter(match=f"cohort:*:{settings.mongo_db}:*"):
                await storage.redis.delete(key)


def user_headers(user=ALICE_ID):
    return {"X-User-ID": user}


def partner_headers(storage):
    return {"X-Partner-Key": storage.settings.partner_api_key.get_secret_value()}


async def submit(client, content, ref=None):
    return await client.post("/v1/documents", headers=user_headers(), json={
        "user_id": ALICE_ID, "title": "Example", "content": content, "client_doc_ref": ref,
    })


async def test_crosswalk_repeat_concurrent_and_ownership(service):
    client, storage, _ = service
    responses = await asyncio.gather(
        submit(client, "apples", "partner-1"),
        submit(client, "oranges", "partner-1"),
    )
    assert sorted(response.status_code for response in responses) == [201, 409]
    accepted = next(response.json() for response in responses if response.status_code == 201)
    assert (await submit(client, "different content", "partner-1")).status_code == 409
    assert set(accepted) == {"document_id", "status"}
    ref_path = "/v1/documents/by-ref/partner-1"
    id_path = f"/v1/documents/{accepted['document_id']}"
    partner = partner_headers(storage)
    document = (await client.get(id_path, headers=user_headers())).json()
    assert accepted == {"document_id": document["document_id"], "status": document["status"]}
    assert (await client.get(ref_path, headers=partner)).json() == document
    same_content = next(value for value in ("apples", "oranges")
                        if content_hash(value) == document["content_hash"])
    assert (await submit(client, same_content, "partner-1")).status_code == 409
    assert (await client.get("/v1/documents/by-ref/unknown", headers=partner)).status_code == 404

    for headers in ({}, {"X-Partner-Key": "invalid"}, user_headers(), user_headers(BOB_ID)):
        response = await client.get(ref_path, headers=headers)
        assert response.status_code == 403
        assert response.json()["service_error_code"] == "partner_access_forbidden"

    assert (await client.get(id_path, headers=partner)).status_code == 400
    missing_path = f"/v1/documents/{ObjectId()}"
    for method, kwargs in (("GET", {}), ("PATCH", {"json": {"content": "Intruder"}})):
        foreign = await client.request(method, id_path, headers=user_headers(BOB_ID), **kwargs)
        missing = await client.request(method, missing_path, headers=user_headers(BOB_ID), **kwargs)
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json() == missing.json()
    assert (await client.get(f"/v1/users/{ALICE_ID}/documents",
                             headers=user_headers(BOB_ID))).status_code == 404
    assert (await client.get("/health")).status_code == 200


async def test_patch_clears_result_and_cache_is_content_addressed(service):
    client, storage, worker = service
    first = await submit(client, "apples apples fruit", "partner-1")
    path = first.headers["location"]
    assert path == f"/v1/documents/{first.json()['document_id']}"
    assert first.json()["status"] == "queued"
    assert await worker.run_once()
    enriching = (await client.get(path, headers=user_headers())).json()
    assert enriching["status"] == "enriching" and enriching["result"] is None
    assert await worker.run_once()
    completed = (await client.get(path, headers=user_headers())).json()
    old = completed["result"]
    assert "summary" not in completed and "tags" not in completed
    assert old["version"] == 1 and old["tags"] == ["apples", "fruit"]

    patched = await client.patch(path, json={"content": "oranges citrus"},
                                 headers={**user_headers(), "X-Content-Version": "1"})
    assert patched.status_code == 202
    assert patched.json()["content_version"] == 2 and patched.json()["result"] is None
    await storage.redis.delete(storage.cache_key(ALICE_ID, old["content_hash"]))
    cached = await submit(client, "apples apples fruit")
    assert cached.json()["status"] == "completed"
    cached_document = await client.get(cached.headers["location"], headers=user_headers())
    assert cached_document.json()["result"] == old
    assert await worker.run_once()
    assert await worker.run_once()
    current = (await client.get("/v1/documents/by-ref/partner-1", headers=partner_headers(storage))).json()
    assert current["result"] == {"version": 2, "content_hash": content_hash("oranges citrus"),
                                 "summary": "oranges citrus", "tags": ["oranges", "citrus"]}
    assert "summary" not in current and "tags" not in current
    listing = await client.get(f"/v1/users/{ALICE_ID}/documents", headers=user_headers())
    item = next(doc for doc in listing.json()["items"] if doc["document_id"] == current["document_id"])
    assert item["result"] == current["result"]
    assert "summary" not in item and "tags" not in item



async def test_patch_fences_inflight_enrichment_and_competing_patch(service, monkeypatch):
    client, storage, worker = service
    response = await submit(client, "first content")
    path = response.headers["location"]
    assert await worker.run_once()

    entered, resume = asyncio.Event(), asyncio.Event()

    async def pause(_seconds):
        entered.set()
        await resume.wait()

    with monkeypatch.context() as patcher:
        patcher.setattr(worker_module, "asyncio", SimpleNamespace(sleep=pause))
        task = asyncio.create_task(worker.run_once())
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            assert not await Worker(storage).run_once()
            responses = await asyncio.gather(*(
                client.patch(path, json={"content": content},
                             headers={**user_headers(), "X-Content-Version": "1"})
                for content in ("second content", "third content")
            ))
            assert sorted(item.status_code for item in responses) == [202, 409]
            accepted = next(item.json() for item in responses if item.status_code == 202)
        finally:
            resume.set()
            await task

    polled = (await client.get(path, headers=user_headers())).json()
    assert polled["status"] == "queued" and polled["result"] is None
    assert await worker.run_once()
    assert await worker.run_once()
    result = (await client.get(path, headers=user_headers())).json()["result"]
    assert result["content_hash"] == accepted["content_hash"]
    assert result["version"] == 2


async def test_enrichment_retry_preserves_summary_and_releases_slot(service, monkeypatch):
    client, storage, worker = service
    first = await submit(client, "processed")
    document_id = first.json()["document_id"]
    identity = {"_id": ObjectId(document_id)}
    assert await worker.run_once()
    before = await storage.documents.find_one(identity)
    monkeypatch.setattr(worker_module.random, "random", lambda: 0.0)
    storage.settings.failure_probability = 0.1
    assert await worker.run_once()
    after = await storage.documents.find_one(identity)
    assert after["status"] == "enriching"
    assert after["stage_one"] == before["stage_one"] and after["attempts"] == 1
    assert after["available_at"] > after["updated_at"]
    assert not await worker.run_once()
    await storage.documents.update_one(identity, {"$set": {"available_at": now()}})
    assert await worker.run_once()
    failed = (await client.get(f"/v1/documents/{document_id}", headers=user_headers())).json()
    assert failed["status"] == "failed"
    assert failed["failure"] == {"stage": "enriching", "code": "simulated_failure"}
    final = await storage.documents.find_one(identity)
    assert final["stage_one"] == before["stage_one"] and "active_slot" not in final


async def test_strict_concurrency_limit_listing_and_redis_degradation(service, monkeypatch):
    client, storage, worker = service
    responses = await asyncio.gather(*(submit(client, f"document {i}") for i in range(10)))
    assert sorted(item.status_code for item in responses) == [201] * 3 + [429] * 7
    await storage.refresh_active_count(ALICE_ID)
    assert await storage.redis.get(storage.active_key(ALICE_ID)) == "3"
    await worker.run_once()
    assert (await submit(client, "blocked while enriching")).status_code == 429

    async def unavailable(*_args, **_kwargs):
        raise ConnectionError("Simulated Redis outage")

    with monkeypatch.context() as patcher:
        for method in ("get", "set", "ping"):
            patcher.setattr(storage.redis, method, unavailable)
        assert (await client.get("/health")).status_code == 503
        assert (await submit(client, "blocked without Redis")).status_code == 429
        # Other queued jobs may sort ahead of the first enrichment.
        for _ in range(3):
            assert await worker.run_once()
            completed = await storage.documents.find_one({"status": "completed"})
            if completed is not None:
                break
        assert completed is not None
        assert (await submit(client, "new active work")).status_code == 201
        completed_path = f"/v1/documents/{completed['_id']}"
        response = await client.patch(completed_path, headers=user_headers(),
                                      json={"content": "blocked PATCH"})
        assert response.status_code == 429
        assert (await client.get(completed_path, headers=user_headers())).json()["content_version"] == 1

    path = f"/v1/users/{ALICE_ID.upper()}/documents"
    first = (await client.get(path, headers=user_headers(), params={"page_size": 1})).json()
    second = (await client.get(path, headers=user_headers(),
                               params={"page_size": 1, "page": 2})).json()
    assert first["has_more"] and first["items"][0]["document_id"] != second["items"][0]["document_id"]
    assert first["items"][0]["created_at"] >= second["items"][0]["created_at"]
    completed = (await client.get(path, headers=user_headers(), params={"status": "completed"})).json()
    assert len(completed["items"]) == 1
    assert (await client.get("/health")).status_code == 200


async def test_expired_lease_is_reclaimed_and_old_attempt_cannot_commit(service, monkeypatch):
    client, storage, worker = service
    response = await submit(client, "lease recovery")
    identity = {"_id": ObjectId(response.json()["document_id"])}
    entered, resume = asyncio.Event(), asyncio.Event()

    async def pause(_seconds):
        entered.set()
        await resume.wait()

    with monkeypatch.context() as patcher:
        patcher.setattr(worker_module, "asyncio", SimpleNamespace(sleep=pause))
        task = asyncio.create_task(worker.run_once())
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            original = await storage.documents.find_one(identity)
            assert original["status"] == "processing" and original["attempts"] == 1
            await storage.documents.update_one(identity, {"$set": {"available_at": now()}})
            patcher.setattr(worker_module, "asyncio", asyncio)
            assert await Worker(storage).run_once()
            replacement = await storage.documents.find_one(identity)
            assert replacement["status"] == "enriching"
        finally:
            resume.set()
            await task

    assert await storage.documents.find_one(identity) == replacement
    assert await worker.run_once()
    final = (await client.get(response.headers["location"], headers=user_headers())).json()
    assert final["status"] == "completed"



async def test_patch_during_processing_supersedes_worker_and_heartbeat(service, monkeypatch):
    client, storage, worker = service
    submitted = await submit(client, "original content")
    path = submitted.headers["location"]
    identity = {"_id": ObjectId(submitted.json()["document_id"])}
    entered, resume = asyncio.Event(), asyncio.Event()
    heartbeat = asyncio.Event()

    async def pause_stage(_seconds):
        entered.set()
        await resume.wait()

    async def pause_heartbeat(_seconds):
        await heartbeat.wait()
        heartbeat.clear()

    with monkeypatch.context() as patcher:
        patcher.setattr(worker_module, "asyncio", SimpleNamespace(sleep=pause_stage))
        patcher.setattr(worker_module, "heartbeat_sleep", pause_heartbeat)
        task = asyncio.create_task(worker.run_once())
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            claimed = await storage.documents.find_one(identity)
            assert claimed["status"] == "processing"
            shorter_lease = now() + timedelta(seconds=5)
            await storage.documents.update_one(identity, {"$set": {"available_at": shorter_lease}})
            heartbeat.set()
            async with asyncio.timeout(5):
                while (await storage.documents.find_one(identity))["available_at"] <= shorter_lease:
                    await asyncio.sleep(0.01)
            assert not await Worker(storage).run_once()
            edited = await client.patch(path, headers=user_headers(), json={"content": "replacement text"})
            assert edited.status_code == 202
            heartbeat.set()
        finally:
            resume.set()
            await task

    current = await storage.documents.find_one(identity)
    assert current["status"] == "queued" and current["content_version"] == 2
    assert "lease_token" not in current and "stage_one" not in current
    assert await worker.run_once()
    assert await worker.run_once()
    result = (await client.get(path, headers=user_headers())).json()["result"]
    assert result["version"] == 2 and result["summary"] == "replacement text"


async def test_processing_terminal_failure_releases_capacity(service):
    client, storage, worker = service
    submitted = await submit(client, "will fail")
    path = submitted.headers["location"]
    storage.settings.stage_attempts = 1
    storage.settings.failure_probability = 1
    assert await worker.run_once()
    failed = (await client.get(path, headers=user_headers())).json()
    assert failed["status"] == "failed"
    assert failed["failure"] == {"stage": "processing", "code": "simulated_failure"}
    assert not await worker.run_once()
    assert await storage.redis.get(storage.active_key(ALICE_ID)) == "0"


async def test_independent_limits_and_idempotent_concurrent_replays(service):
    client, storage, worker = service

    async def send(user, key, content, ref=None):
        return await client.post(
            "/documents",
            headers={**user_headers(user), "Idempotency-Key": key},
            json={"user_id": user, "title": "Example", "content": content, "client_doc_ref": ref},
        )

    duplicate = await asyncio.gather(*(
        send(user, "shared", "first", "idempotency-ref")
        for user in (ALICE_ID, ALICE_ID.upper()) * 4
    ))
    assert {response.status_code for response in duplicate} == {201}
    assert len({response.json()["document_id"] for response in duplicate}) == 1
    assert await storage.documents.count_documents({}) == 1
    assert (await storage.documents.find_one({}))["user_id"] == ALICE_ID
    conflict = await send(ALICE_ID, "shared", "changed", "idempotency-ref")
    assert conflict.status_code == 409 and conflict.json()["service_error_code"] == "idempotency_conflict"

    responses = await asyncio.gather(*(
        send(user, key, f"{user} {key}")
        for user, keys in ((ALICE_ID, ("a", "b", "c")), (BOB_ID, ("shared", "a", "b", "c")))
        for key in keys
    ))
    assert sorted(response.status_code for response in responses[:3]) == [201, 201, 429]
    assert sorted(response.status_code for response in responses[3:]) == [201, 201, 201, 429]
    original = duplicate[0].json()["document_id"]
    replay = await send(ALICE_ID, "shared", "first", "idempotency-ref")
    assert replay.status_code == 201 and replay.json()["document_id"] == original
    path = replay.headers["location"]
    patched = await client.patch(path, headers=user_headers(), json={"content": "updated"})
    assert patched.status_code == 202
    replay = await send(ALICE_ID, "shared", "first", "idempotency-ref")
    assert replay.json()["document_id"] == original

    while await worker.run_once():
        pass
    cached = await send(ALICE_ID, "cache", "updated")
    assert cached.json()["status"] == "completed"
    assert (await send(ALICE_ID, "cache", "updated")).json() == cached.json()
