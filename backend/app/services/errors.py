"""Service-layer exceptions. The API layer turns them into the ApiError envelope."""
from __future__ import annotations

from typing import Any


class ApiError(Exception):
    status: int = 500
    code: str = "internal_error"

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class BadRequest(ApiError):
    status, code = 400, "bad_request"


class Forbidden(ApiError):
    status, code = 403, "forbidden"


class NotFound(ApiError):
    status, code = 404, "not_found"


class Conflict(ApiError):
    status, code = 409, "conflict"


class ValidationFailed(ApiError):
    status, code = 422, "validation_error"

    def __init__(self, fields: dict[str, str], message: str = "Invalid request body") -> None:
        super().__init__(message, {"fields": fields})
        self.fields = fields


class ModelUnavailable(ApiError):
    status, code = 503, "model_unavailable"

    def __init__(self, message: str = "The risk model has not been trained yet. Run scripts/train_model.py.") -> None:
        super().__init__(message, None)


class AiUnavailable(ApiError):
    status, code = 500, "internal_error"

    def __init__(self, message: str = "The AI layer (app.ai.service) is not available.") -> None:
        super().__init__(message, None)
