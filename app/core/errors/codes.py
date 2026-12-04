from app.core.errors.base import ServiceErrorCode


class ServiceGenericErrorCode(ServiceErrorCode):
    UNPROCESSABLE_ENTITY = "SERVICE01001", "Unprocessable Entity"
    INTERNAL_SERVER_ERROR = "SERVICE01002", "Internal Server Error"
    STORAGE_UNAVAILABLE = "SERVICE01003", "Document storage unavailable"
