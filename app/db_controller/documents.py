from uuid import UUID

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.api.errors.exceptions import (
    ActiveDocumentLimit,
    ContentVersionChanged,
    DocumentNotFound,
    ExternalReferenceUnavailable,
    IdempotencyConflict,
    ReferenceWriteForbidden,
    SubmissionForbidden,
)
from app.core.settings.prod import ProdSettings
from app.core.utils.datetime import now
from app.db.storage import Storage, content_hash
from app.db_controller.utils import owned_document, public_document
from app.schemas.documents import ContentInput, Document, DocumentPage, Identifier, Status, Submission


class DocumentController:
    def __init__(self, db: Storage) -> None:
        self.db = db

    async def _reject_duplicate_ref(self, ref: str | None) -> None:
        if ref is not None and await self.db.documents.find_one(
            {"client_doc_ref": {"$eq": ref, "$exists": True}},
            {"_id": 1}, hint="external_ref",
        ):
            raise ExternalReferenceUnavailable()

    async def _replayed_submission(
        self, owner: str, key: str | None, fingerprint: str
    ) -> Document | None:
        if key is None:
            return None
        row = await self.db.documents.find_one(
            {"user_id": owner, "idempotency_key": {"$eq": key, "$exists": True}},
            hint="submission_key",
        )
        if row is None:
            return None
        if row["submission_fingerprint"] != fingerprint:
            raise IdempotencyConflict()
        return public_document(row)

    async def submit(
        self, body: Submission, owner: str, idempotency_key: str | None = None
    ) -> Document:
        if owner != str(body.user_id):
            raise SubmissionForbidden()
        settings = self.db.settings
        if (body.client_doc_ref is not None and isinstance(settings, ProdSettings)
                and body.user_id not in settings.partner_ref_writers):
            raise ReferenceWriteForbidden()
        fingerprint = content_hash(body.model_dump_json()) if idempotency_key is not None else ""
        if replay := await self._replayed_submission(owner, idempotency_key, fingerprint):
            return replay
        try:
            await self._reject_duplicate_ref(body.client_doc_ref)
        except ExternalReferenceUnavailable:
            if replay := await self._replayed_submission(owner, idempotency_key, fingerprint):
                return replay
            raise
        timestamp = now()
        digest = content_hash(body.content)
        row = body.model_dump(mode="json", exclude_none=True)
        row.update(_id=ObjectId(), content_version=1, content_hash=digest,
                   created_at=timestamp, updated_at=timestamp, attempts=0)
        if idempotency_key is not None:
            row.update(idempotency_key=idempotency_key, submission_fingerprint=fingerprint)
        cached = await self.db.cached_result(owner, digest)
        if cached is not None:
            row.update(status=Status.COMPLETED,
                       result={**cached.model_dump(), "version": 1, "content_hash": digest})
            try:
                await self.db.documents.insert_one(row)
            except DuplicateKeyError:
                if replay := await self._replayed_submission(owner, idempotency_key, fingerprint):
                    return replay
                raise ExternalReferenceUnavailable() from None
        else:
            row.update(status=Status.QUEUED, available_at=timestamp)
            for slot in await self.db.slots(owner):
                row["active_slot"] = slot
                try:
                    await self.db.documents.insert_one(row)
                except DuplicateKeyError:
                    if replay := await self._replayed_submission(owner, idempotency_key, fingerprint):
                        return replay
                    continue
                await self.db.refresh_active_count(owner)
                break
            else:
                try:
                    await self._reject_duplicate_ref(body.client_doc_ref)
                except ExternalReferenceUnavailable:
                    if replay := await self._replayed_submission(owner, idempotency_key, fingerprint):
                        return replay
                    raise
                if replay := await self._replayed_submission(owner, idempotency_key, fingerprint):
                    return replay
                raise ActiveDocumentLimit()
        return public_document(row)

    async def by_ref(self, client_doc_ref: Identifier) -> Document:
        row = await self.db.documents.find_one(
            {"client_doc_ref": {"$eq": client_doc_ref, "$exists": True}},
            hint="external_ref",
        )
        if row is None:
            raise DocumentNotFound()
        return public_document(row)

    async def get_document(self, document_id: str, owner: str) -> Document:
        identity = owned_document(document_id, owner)
        row = await self.db.documents.find_one(identity)
        if row is None:
            raise DocumentNotFound()
        return public_document(row)

    async def patch_document(
        self,
        document_id: str,
        body: ContentInput,
        owner: str,
        expected_version: int | None = None,
    ) -> Document:
        identity = owned_document(document_id, owner)
        current = await self.db.documents.find_one(identity, {"content_version": 1})
        if current is None:
            raise DocumentNotFound()
        version = current["content_version"]
        if expected_version is not None and expected_version != version:
            raise ContentVersionChanged()

        timestamp = now()
        fields = {"content": body.content, "content_hash": content_hash(body.content),
                  "status": Status.QUEUED, "available_at": timestamp,
                  "updated_at": timestamp, "attempts": 0}
        update = {"$set": fields, "$inc": {"content_version": 1},
                  "$unset": dict.fromkeys(("result", "stage_one", "failure", "lease_token"), "")}
        versioned = {**identity, "content_version": version}
        row = await self.db.documents.find_one_and_update(
            {**versioned, "active_slot": {"$exists": True}}, update,
            return_document=ReturnDocument.AFTER,
        )
        if row is not None:
            return public_document(row)

        for slot in await self.db.slots(owner):
            try:
                row = await self.db.documents.find_one_and_update(
                    {**versioned, "active_slot": {"$exists": False}},
                    {**update, "$set": {**fields, "active_slot": slot}},
                    return_document=ReturnDocument.AFTER,
                )
            except DuplicateKeyError:
                continue
            if row is not None:
                await self.db.refresh_active_count(owner)
                return public_document(row)
            break

        if not await self.db.documents.find_one(versioned, {"_id": 1}):
            raise ContentVersionChanged()
        raise ActiveDocumentLimit()

    async def list_documents(
        self,
        user_id: UUID,
        owner: str,
        page: int,
        page_size: int,
        status: Status | None,
    ) -> DocumentPage:
        if owner != str(user_id):
            raise DocumentNotFound()
        query = {"user_id": owner}
        if status is not None:
            query["status"] = status
        cursor = self.db.documents.find(query, {"content": 0, "stage_one": 0}).sort(
            [("created_at", -1), ("_id", -1)]
        ).skip((page - 1) * page_size).limit(page_size + 1)
        rows = await cursor.to_list()
        return DocumentPage(items=[public_document(row) for row in rows[:page_size]],
                            page=page, page_size=page_size, has_more=len(rows) > page_size)
