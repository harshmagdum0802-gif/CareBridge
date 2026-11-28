"""One JSON error envelope for every non-2xx response (API contract section 1)."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.services.errors import ApiError

logger = logging.getLogger("carebridge.api")

_STATUS_CODES = {400: "bad_request", 403: "forbidden", 404: "not_found", 405: "bad_request", 409: "conflict",
                 413: "bad_request", 415: "bad_request", 422: "validation_error", 503: "model_unavailable"}


def envelope(status: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message, "details": details}})


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        if exc.status >= 500 and exc.code == "internal_error":
            logger.error("Internal error: %s", exc.message)
        return envelope(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        fields: dict[str, str] = {}
        in_body = False
        for error in exc.errors():
            location = [str(part) for part in error.get("loc", ())]
            if location and location[0] == "body":
                in_body = True
                location = location[1:]
            elif location and location[0] in ("query", "path", "header", "cookie"):
                location = location[1:]
            message = str(error.get("msg", "invalid value"))
            fields[".".join(location) or "body"] = message[0].lower() + message[1:] if message else "invalid value"
        if in_body:
            return envelope(422, "validation_error", "Invalid request body", {"fields": fields})
        return envelope(400, "bad_request", "Malformed request parameter", {"fields": fields})

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(exc.status_code, "internal_error" if exc.status_code >= 500 else "bad_request")
        return envelope(exc.status_code, code, str(exc.detail), None)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return envelope(500, "internal_error", f"Unexpected server error: {type(exc).__name__}", None)
