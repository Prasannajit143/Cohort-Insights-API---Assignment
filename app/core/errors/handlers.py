import logging
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.utils import is_body_allowed_for_status_code
from pymongo.errors import PyMongoError
from starlette.exceptions import HTTPException

from app.core.errors.base import ServiceError
from app.core.errors.codes import ServiceGenericErrorCode
from app.schemas.documents import Document, DocumentPage, SubmissionResponse, patched_document_example

logger = logging.getLogger(__name__)


def error_response(
    status_code: int,
    error_code: str,
    detail: Any,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        {
            "detail": jsonable_encoder(detail),
            "http_status_code": status_code,
            "service_error_code": error_code,
        },
        status_code=status_code,
        headers=headers,
    )


async def validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
    errors = [{key: item[key] for key in ("loc", "msg", "type")} for item in error.errors()]
    return error_response(422, ServiceGenericErrorCode.UNPROCESSABLE_ENTITY, errors)


async def http_error(_: Request, error: HTTPException | ServiceError) -> Response:
    if not is_body_allowed_for_status_code(error.status_code):
        return Response(status_code=error.status_code, headers=error.headers)

    if isinstance(error, ServiceError):
        code = error.service_error_code
    else:
        try:
            code = HTTPStatus(error.status_code).name.lower()
        except ValueError:
            code = f"http_{error.status_code}"
    return error_response(error.status_code, code, error.detail, error.headers)


async def mongo_error(request: Request, error: PyMongoError) -> JSONResponse:
    code = ServiceGenericErrorCode.STORAGE_UNAVAILABLE
    logger.error(
        "mongodb_request_failed",
        extra={
            "method": request.method,
            "route": getattr(request.scope.get("route"), "path", None),
            "status_code": 503,
            "service_error_code": code,
        },
        exc_info=error,
    )
    return error_response(503, code, code.phrase)


async def unhandled_error(request: Request, error: Exception) -> JSONResponse:
    code = ServiceGenericErrorCode.INTERNAL_SERVER_ERROR
    logger.error(
        "unhandled_request_error",
        extra={
            "method": request.method,
            "route": getattr(request.scope.get("route"), "path", None),
            "status_code": 500,
            "service_error_code": code,
        },
        exc_info=error,
    )
    return error_response(500, code, code.phrase)


def add_exception_handlers(application: FastAPI) -> None:
    application.add_exception_handler(RequestValidationError, validation_error)
    application.add_exception_handler(HTTPException, http_error)
    application.add_exception_handler(ServiceError, http_error)
    application.add_exception_handler(PyMongoError, mongo_error)
    application.add_exception_handler(Exception, unhandled_error)

    original_openapi = application.openapi

    def openapi() -> dict[str, Any]:
        schema = original_openapi()
        components = schema.get("components", {}).get("schemas", {})
        # FastAPI drops nulls when encoding OpenAPI. Keep explicit nulls in
        # examples because pending document responses include those fields.
        response_examples = {}
        for model in (Document, DocumentPage, SubmissionResponse):
            name = model.__name__
            if name in components:
                examples = model.model_config["json_schema_extra"]["examples"]
                components[name]["examples"] = examples
                response_examples[f"#/components/schemas/{name}"] = examples
        for path in schema["paths"].values():
            for method, operation in path.items():
                for response in operation.get("responses", {}).values():
                    media = response.get("content", {}).get("application/json", {})
                    examples = response_examples.get(media.get("schema", {}).get("$ref"))
                    if examples is not None:
                        if method == "patch":
                            media["example"] = patched_document_example
                        else:
                            media["examples"] = {
                                example.get("status", "completed"): {"value": example}
                                for example in examples
                            }
        validation = components.get("HTTPValidationError")
        if validation is not None:
            validation["properties"].update(
                http_status_code={"type": "integer", "const": 422},
                service_error_code={
                    "type": "string",
                    "const": ServiceGenericErrorCode.UNPROCESSABLE_ENTITY.value,
                },
            )
            validation["required"] = ["detail", "http_status_code", "service_error_code"]
        return schema

    application.openapi = openapi
