from typing import Any

from app.core.errors.base import ServiceError


def generate_error_responses(*errors: type[ServiceError]) -> dict[int | str, dict[str, Any]]:
    responses: dict[int | str, dict[str, Any]] = {}
    for error in errors:
        status = error.status_code
        code = error.service_error_code
        response = responses.setdefault(status, {
            "description": "Possible errors for this status code.",
            "content": {"application/json": {"examples": {}}},
        })
        response["content"]["application/json"]["examples"][code.value] = {
            "summary": code.phrase,
            "value": {
                "detail": code.phrase,
                "http_status_code": status,
                "service_error_code": code.value,
            },
        }
    return responses
