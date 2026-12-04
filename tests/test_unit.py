import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from httpx import ASGITransport, AsyncClient
from pymongo.errors import PyMongoError
from pydantic import ValidationError

from app.core.errors.codes import ServiceGenericErrorCode
from app.core.logging import JsonFormatter
from app.core.routers.dependencies import get_storage
from app.core.settings import load_settings
from app.core.settings.app import Settings
from app.core.settings.prod import ProdSettings
from app import worker as worker_module
from app.worker import Worker
from app.core.utils.datetime import now
from app.db.storage import content_hash
from app.db_controller.documents import public_document
from app.main import create_app
from app.schemas.documents import ContentInput, Submission
from app.services.pipeline import keywords, summarize

ALICE_ID = "8b36ec52-4848-4cf3-8cf0-623b020bc885"
BOB_ID = "0994c143-1007-4e0a-a0a2-0c73fceb3c73"



@pytest.mark.parametrize("content", ["", " \n", "\ud800", "a" * 100_001])
def test_invalid_content(content):
    with pytest.raises(ValidationError):
        ContentInput(content=content)


def test_mock_pipeline_and_hash():
    summary = summarize("Apples apples cloud cloud mango pear fig")
    assert keywords(summary) == ["apples", "cloud", "mango", "pear"]
    assert content_hash("text") != content_hash("text ")


@pytest.mark.parametrize("status,version,digest,visible", [
    ("completed", 2, "current", True),
    ("completed", 1, "current", False),
    ("completed", 2, "old", False),
    ("enriching", 2, "current", False),
])
def test_result_exposure(status, version, digest, visible):
    snapshot = {
        "_id": ObjectId(), "user_id": ALICE_ID, "title": "Test",
        "created_at": now(), "updated_at": now(), "status": status,
        "content_version": 2, "content_hash": "current", "attempts": 0,
        "result": {"version": version, "content_hash": digest, "summary": "text", "tags": []},
    }
    assert (public_document(snapshot).result is not None) is visible


@pytest.mark.parametrize(
    "prefix, path", [("", "/documents"), ("", "/v1/documents"),
                     ("cohort/", "/cohort/v1/documents")],
)
async def test_authentication_and_input_validation(prefix, path):
    settings = Settings(ms_prefix=prefix)
    app = create_app(settings)
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(settings=settings)
    valid_headers = {"X-User-ID": ALICE_ID}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = Submission(user_id=ALICE_ID, title="A", content="abc").model_dump(mode="json")
        for headers in ({}, {"X-User-ID": ""}, {"X-User-ID": "alice"},
                        {"X-User-ID": "a" * 129}):
            response = await client.post(path, json=body, headers=headers)
            assert response.status_code == 400
            assert response.json() == {
                "detail": "Valid X-User-ID header required",
                "http_status_code": 400,
                "service_error_code": "invalid_user_identity",
            }
        invalid = await client.post(path, json={**body, "user_id": "alice"}, headers=valid_headers)
        assert invalid.status_code == 422
        invalid = await client.get("/users/alice/documents", headers=valid_headers)
        assert invalid.status_code == 422
        response = await client.post(path, json={**body, "user_id": BOB_ID},
                                     headers=valid_headers)
        assert response.status_code == 403
        assert response.json()["service_error_code"] == "submission_forbidden"
        response = await client.post(path, json={**body, "content": " "}, headers=valid_headers)
        assert response.status_code == 422
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json()["service_error_code"] == ServiceGenericErrorCode.UNPROCESSABLE_ENTITY
        assert "input" not in response.json()["detail"][0]
        response = await client.get(f"{path}/invalid", headers=valid_headers)
        assert response.status_code == 404
        assert response.json()["service_error_code"] == "document_not_found"

async def test_partner_lookup_disabled_without_configured_key(caplog):
    app = create_app(Settings(ms_prefix="", partner_api_key=""))
    caplog.set_level(logging.INFO, logger="app.core.middlewares.handlers")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            "/v1/documents/by-ref/cms-101?filter=private-query",
            headers={"X-Partner-Key": "any-value"},
        )
    assert response.status_code == 403
    assert response.json()["service_error_code"] == "partner_access_forbidden"
    (record,) = [record for record in caplog.records if record.msg == "http_request"]
    formatted = JsonFormatter().format(record)
    entry = json.loads(formatted)
    assert entry["method"] == "GET"
    assert entry["route"].endswith("/by-ref/{client_doc_ref}")
    assert entry["status_code"] == 403
    assert entry["duration_ms"] >= 0
    for private_value in ("cms-101", "any-value", "private-query"):
        assert private_value not in formatted


async def test_storage_request_failure_logs_exception_type(caplog):
    app = create_app()

    async def unavailable_storage():
        raise PyMongoError("private database diagnostics")

    app.dependency_overrides[get_storage] = unavailable_storage
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 503
    (record,) = [
        record for record in caplog.records if record.msg == "mongodb_request_failed"
    ]
    formatted = JsonFormatter().format(record)
    entry = json.loads(formatted)
    assert entry["route"] == "/health"
    assert entry["error"] == "PyMongoError"
    assert entry["service_error_code"] == ServiceGenericErrorCode.STORAGE_UNAVAILABLE
    assert "private database diagnostics" not in formatted


def test_openapi_documents_endpoint_specific_headers():
    schema = create_app().openapi()
    assert schema["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    for path, methods in schema["paths"].items():
        for operation in methods.values():
            headers = {p["name"] for p in operation.get("parameters", []) if p["in"] == "header"}
            if path == "/health":
                assert headers == set()
            elif "/by-ref/" in path:
                assert headers == {"X-Partner-Key"}
            else:
                assert "X-User-ID" in headers
                assert "X-Partner-Key" not in headers
                assert {"HTTPBearer": []} in operation["security"]
                if path == "/v1/documents" and "requestBody" in operation:
                    assert "Idempotency-Key" in headers


async def test_idle_polling_backs_off_to_sixty_seconds_and_resets(monkeypatch):
    worker = Worker(SimpleNamespace(settings=Settings()))
    worker.run_once = AsyncMock(side_effect=[False] * 9 + [True, False, False, asyncio.CancelledError])
    sleep = AsyncMock()
    monkeypatch.setattr(worker_module, "asyncio", SimpleNamespace(sleep=sleep))
    with pytest.raises(asyncio.CancelledError):
        await worker.run()
    assert [call.args[0] for call in sleep.await_args_list] == [
        0.5, 1, 2, 4, 8, 16, 32, 60, 60, 0.5, 1,
    ]


async def test_production_identity_comes_from_bearer_credential():
    token = "test-only-credential"
    app = create_app(ProdSettings(
        allowed_hosts=["test"], mongo_uri="mongodb://localhost", redis_url="redis://localhost",
        user_token_hashes={content_hash(token): ALICE_ID},
    ))
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(settings=app.state.settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        for credential in ({}, {"Authorization": "Bearer wrong"}):
            response = await client.get(f"/users/{ALICE_ID}/documents", headers={"X-User-ID": ALICE_ID, **credential})
            assert response.status_code == 401
            assert response.headers["WWW-Authenticate"] == "Bearer"
        headers = {"Authorization": f"Bearer {token}", "X-User-ID": BOB_ID}
        assert (await client.get(f"/users/{BOB_ID}/documents", headers=headers)).status_code == 404
        body = {"user_id": ALICE_ID, "content": "test", "title": "Test", "client_doc_ref": "reserved"}
        response = await client.post("/documents", headers=headers, json=body)
        assert response.status_code == 403
        assert response.json()["service_error_code"] == "reference_write_forbidden"


def test_dotenv_profiles_are_isolated_and_process_values_win(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("APP_ENV", "MONGO_DB", "MONGO_URI", "REDIS_URL", "ALLOWED_HOSTS", "CACHE_TTL"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("APP_ENV=sandbox\nMONGO_DB=local_db\nCACHE_TTL=123\n")
    for profile in ("sandbox", "prod"):
        (tmp_path / f".env.{profile}").write_text(
            f'MONGO_DB={profile}_db\nMONGO_URI=mongodb://{profile}\n'
            f'REDIS_URL=redis://{profile}\nALLOWED_HOSTS=["{profile}.example"]\n'
        )

    sandbox = load_settings()
    assert sandbox.mongo_db == "sandbox_db"
    assert sandbox.mongo_uri == "mongodb://sandbox"
    assert sandbox.cache_ttl == 3600

    monkeypatch.setenv("APP_ENV", "prod")
    prod = load_settings()
    assert prod.mongo_db == "prod_db"
    assert prod.redis_url == "redis://prod"
    assert prod.allowed_hosts == ["prod.example"]

    monkeypatch.setenv("MONGO_DB", "prod_override")
    assert load_settings().mongo_db == "prod_override"

    monkeypatch.delenv("MONGO_DB")
    monkeypatch.setenv("APP_ENV", "local")
    assert load_settings().mongo_db == "local_db"


def test_swagger_response_examples_include_fields_returned_by_document_routes():
    spec = create_app(Settings(ms_prefix="")).openapi()["paths"]
    submit = spec["/v1/documents"]["post"]["responses"]["201"]["content"]["application/json"]
    assert set(submit["examples"]) == {"queued", "completed"}
    for path in ("/v1/documents/{document_id}", "/v1/documents/by-ref/{client_doc_ref}"):
        examples = spec[path]["get"]["responses"]["200"]["content"]["application/json"]["examples"]
        pending = examples["queued"]["value"]
        assert pending["result"] is pending["failure"] is None
        completed = examples["completed"]["value"]
        assert "summary" not in completed and "tags" not in completed
        assert completed["result"]["summary"] and completed["result"]["tags"]
    listing = spec["/v1/users/{user_id}/documents"]["get"]["responses"]["200"]
    assert listing["content"]["application/json"]["examples"]["completed"]["value"]["items"][0] == completed
    patch = spec["/v1/documents/{document_id}"]["patch"]["responses"]["202"]["content"]["application/json"]
    assert patch["example"]["status"] == "queued"
    assert patch["example"]["content_version"] == 2
    assert patch["example"]["result"] is None
