import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, Query, Request, Response, status

from app.api.errors.exceptions import (
    ActiveDocumentLimit,
    ContentVersionChanged,
    DocumentNotFound,
    ExternalReferenceUnavailable,
    IdempotencyConflict,
    InvalidCredentials,
    InvalidUserIdentity,
    ReferenceWriteForbidden,
    PartnerAccessForbidden,
    SubmissionForbidden,
)
from app.api.errors.utils import generate_error_responses
from app.core.routers.dependencies import DB
from app.core.security.auth import Owner, require_partner
from app.db_controller.documents import DocumentController
from app.schemas.documents import (
    ContentInput,
    Document,
    DocumentPage,
    Identifier,
    Status,
    Submission,
    SubmissionResponse,
)

logger = logging.getLogger(__name__)


def get_document_controller(db: DB) -> DocumentController:
    return DocumentController(db)


Documents = Annotated[DocumentController, Depends(get_document_controller)]

documents_router = APIRouter()
users_router = APIRouter(
    responses=generate_error_responses(InvalidCredentials, InvalidUserIdentity, DocumentNotFound),
)
document_lookup_errors = generate_error_responses(InvalidCredentials, InvalidUserIdentity, DocumentNotFound)


@documents_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses=generate_error_responses(
        InvalidCredentials, InvalidUserIdentity, SubmissionForbidden, ReferenceWriteForbidden,
        ExternalReferenceUnavailable, IdempotencyConflict, ActiveDocumentLimit,
    ),
)
async def submit(
    body: Annotated[Submission, Body(examples=[{
        "user_id": "8b36ec52-4848-4cf3-8cf0-623b020bc885",
        "title": "Orchard notes",
        "content": "Apples apples citrus fruit",
        "client_doc_ref": "cms-101",
    }])],
    owner: Owner,
    documents: Documents,
    request: Request,
    response: Response,
    idempotency_key: Annotated[Identifier | None, Header(alias="Idempotency-Key")] = None,
) -> SubmissionResponse:
    document = await documents.submit(body, owner, idempotency_key)
    logger.info("document_submitted", extra={
        "document_id": document.document_id,
        "version": document.content_version,
        "status": document.status,
    })
    response.headers["Location"] = f"{request.url.path}/{document.document_id}"
    return SubmissionResponse(status=document.status, document_id=document.document_id)


@documents_router.get(
    "/by-ref/{client_doc_ref}",
    dependencies=[Depends(require_partner)],
    responses=generate_error_responses(PartnerAccessForbidden, DocumentNotFound),
)
async def by_ref(client_doc_ref: Identifier, documents: Documents) -> Document:
    return await documents.by_ref(client_doc_ref)


@documents_router.get("/{document_id}", responses=document_lookup_errors)
async def get_document(document_id: str, owner: Owner, documents: Documents) -> Document:
    return await documents.get_document(document_id, owner)


@documents_router.patch(
    "/{document_id}",
    status_code=status.HTTP_202_ACCEPTED,
    responses=generate_error_responses(
        InvalidCredentials, InvalidUserIdentity, DocumentNotFound, ContentVersionChanged, ActiveDocumentLimit,
    ),
)
async def patch_document(
    document_id: str,
    body: Annotated[ContentInput, Body(examples=[{"content": "Updated orchard notes"}])],
    owner: Owner,
    documents: Documents,
    expected_version: Annotated[int | None, Header(alias="X-Content-Version", ge=1)] = None,
) -> Document:
    document = await documents.patch_document(document_id, body, owner, expected_version)
    logger.info("document_requeued", extra={
        "document_id": document.document_id,
        "version": document.content_version,
        "status": document.status,
    })
    return document


@users_router.get("/{user_id}/documents")
async def list_documents(
    user_id: UUID,
    owner: Owner,
    documents: Documents,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    status: Status | None = None,
) -> DocumentPage:
    return await documents.list_documents(user_id, owner, page, page_size, status)
