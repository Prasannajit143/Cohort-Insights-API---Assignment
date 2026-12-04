from fastapi import status

from app.api.errors.codes import ServiceExceptionCodes
from app.core.errors.base import ServiceError


class InvalidCredentials(ServiceError):
    status_code = status.HTTP_401_UNAUTHORIZED
    service_error_code = ServiceExceptionCodes.INVALID_CREDENTIALS
    headers = {"WWW-Authenticate": "Bearer"}


class ReferenceWriteForbidden(ServiceError):
    status_code = status.HTTP_403_FORBIDDEN
    service_error_code = ServiceExceptionCodes.REFERENCE_WRITE_FORBIDDEN


class IdempotencyConflict(ServiceError):
    status_code = status.HTTP_409_CONFLICT
    service_error_code = ServiceExceptionCodes.IDEMPOTENCY_CONFLICT


class InvalidUserIdentity(ServiceError):
    status_code = status.HTTP_400_BAD_REQUEST
    service_error_code = ServiceExceptionCodes.INVALID_USER_IDENTITY


class PartnerAccessForbidden(ServiceError):
    status_code = status.HTTP_403_FORBIDDEN
    service_error_code = ServiceExceptionCodes.PARTNER_ACCESS_FORBIDDEN


class SubmissionForbidden(ServiceError):
    status_code = status.HTTP_403_FORBIDDEN
    service_error_code = ServiceExceptionCodes.SUBMISSION_FORBIDDEN


class DocumentNotFound(ServiceError):
    status_code = status.HTTP_404_NOT_FOUND
    service_error_code = ServiceExceptionCodes.DOCUMENT_NOT_FOUND


class ExternalReferenceUnavailable(ServiceError):
    status_code = status.HTTP_409_CONFLICT
    service_error_code = ServiceExceptionCodes.EXTERNAL_REFERENCE_UNAVAILABLE


class ContentVersionChanged(ServiceError):
    status_code = status.HTTP_409_CONFLICT
    service_error_code = ServiceExceptionCodes.CONTENT_VERSION_CHANGED


class ActiveDocumentLimit(ServiceError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    service_error_code = ServiceExceptionCodes.ACTIVE_DOCUMENT_LIMIT
    headers = {"Retry-After": "5"}
