from datetime import datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Identifier = Annotated[str, StringConstraints(
    min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$"
)]


class Status(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    ENRICHING = "enriching"
    COMPLETED = "completed"
    FAILED = "failed"


class Stage(StrEnum):
    PROCESSING = "processing"
    ENRICHING = "enriching"


class ContentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: Annotated[str, Field(min_length=1, max_length=100_000)]

    @field_validator("content")
    @classmethod
    def reject_blank_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Content must contain a non-whitespace character")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Content must be valid Unicode") from None
        return value


class Submission(ContentInput):
    user_id: UUID
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    client_doc_ref: Identifier | None = None

    @field_validator("title")
    @classmethod
    def valid_title(cls, value: str) -> str:
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Title must be valid Unicode") from None
        return value


class SubmissionResponse(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"status": "queued", "document_id": "507f1f77bcf86cd799439011"},
        {"status": "completed", "document_id": "507f1f77bcf86cd799439012"},
    ]})

    status: Status
    document_id: str


class ContentResult(BaseModel):
    summary: str
    tags: list[str]


class Result(BaseModel):
    version: int
    content_hash: str
    summary: str
    tags: list[str]


class Failure(BaseModel):
    stage: Stage
    code: str


document_example = {
    "document_id": "507f1f77bcf86cd799439011",
    "user_id": "8b36ec52-4848-4cf3-8cf0-623b020bc885",
    "title": "Orchard notes",
    "client_doc_ref": "cms-101",
    "status": "queued",
    "content_version": 1,
    "content_hash": "6e3cc54a25240a990c34c5801ca43e2009de8d9bb366e6d6d385aba1752c774f",
    "created_at": "2026-01-01T12:00:00Z",
    "updated_at": "2026-01-01T12:00:00Z",
    "result": None,
    "failure": None,
    "attempts": 0,
}


completed_document_example = {
    **document_example,
    "status": "completed",
    "updated_at": "2026-01-01T12:00:28Z",
    "attempts": 1,
}
completed_document_example["result"] = {
    "version": completed_document_example["content_version"],
    "content_hash": completed_document_example["content_hash"],
    "summary": "Apples apples citrus fruit",
    "tags": ["apples", "citrus", "fruit"],
}

patched_document_example = {
    **document_example,
    "content_version": 2,
    "content_hash": "2aef12636bb5eb8d3be81387a3135548d1cab6f83d17a4355069252dd1bb2ddc",
    "updated_at": "2026-01-01T12:01:00Z",
}


class Document(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [completed_document_example, document_example]})

    document_id: str
    user_id: str
    title: str
    client_doc_ref: str | None = None
    status: Status
    content_version: int
    content_hash: str
    created_at: datetime
    updated_at: datetime
    result: Result | None = None
    failure: Failure | None = None
    attempts: int


class DocumentPage(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "items": [completed_document_example],
        "page": 1,
        "page_size": 20,
        "has_more": False,
    }]})

    items: list[Document]
    page: int
    page_size: int
    has_more: bool
