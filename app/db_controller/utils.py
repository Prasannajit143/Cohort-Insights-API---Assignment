from bson import ObjectId

from app.api.errors.exceptions import DocumentNotFound
from app.schemas.documents import Document, Status


def owned_document(document_id: str, owner: str) -> dict:
    if not ObjectId.is_valid(document_id):
        raise DocumentNotFound()
    return {"_id": ObjectId(document_id), "user_id": owner}


def public_document(row: dict) -> Document:
    result = row.get("result")
    if result and (row["status"] != Status.COMPLETED
                   or result["version"] != row["content_version"]
                   or result["content_hash"] != row["content_hash"]):
        result = None
    return Document(document_id=str(row["_id"]), **{**row, "result": result})
