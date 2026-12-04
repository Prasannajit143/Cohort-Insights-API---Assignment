from app.core.errors.base import ServiceErrorCode


class ServiceExceptionCodes(ServiceErrorCode):
    INVALID_CREDENTIALS = "invalid_credentials", "Valid Bearer token required"
    REFERENCE_WRITE_FORBIDDEN = "reference_write_forbidden", "Caller cannot create an external reference"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict", "Idempotency key already used for a different submission"
    INVALID_USER_IDENTITY = "invalid_user_identity", "Valid X-User-ID header required"
    PARTNER_ACCESS_FORBIDDEN = "partner_access_forbidden", "Valid X-Partner-Key header required"
    SUBMISSION_FORBIDDEN = "submission_forbidden", "Cannot submit for another user"
    DOCUMENT_NOT_FOUND = "document_not_found", "Document not found"
    EXTERNAL_REFERENCE_UNAVAILABLE = (
        "external_reference_unavailable", "External reference unavailable"
    )
    CONTENT_VERSION_CHANGED = "content_version_changed", "Content version changed"
    ACTIVE_DOCUMENT_LIMIT = "active_document_limit", "At most three documents can be active"

