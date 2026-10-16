from dataclasses import dataclass

from flask import current_app, jsonify, request
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException


@dataclass
class ApiError(Exception):
    status: int
    code: str
    message: str
    error_type: str = "api_error"
    field: str | None = None
    retry_after: int | None = None


def register_error_handlers(app) -> None:
    @app.errorhandler(ApiError)
    def handle_api_error(error: ApiError):
        payload = {
            "error": {
                "type": error.error_type,
                "code": error.code,
                "message": error.message,
                "request_id": request.environ.get("request_id"),
            }
        }
        if error.field is not None:
            payload["error"]["field"] = error.field
        response = jsonify(payload)
        if error.retry_after is not None:
            response.headers["Retry-After"] = str(error.retry_after)
        return response, error.status

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException):
        status = error.code or 500
        known_errors = {
            404: ("resource_not_found", "not_found_error"),
            405: ("method_not_allowed", "invalid_request_error"),
        }
        code, error_type = known_errors.get(status, ("internal_error", "api_error"))
        payload = {
            "error": {
                "type": error_type,
                "code": code,
                "message": "The requested resource could not be found."
                if status == 404
                else (
                    "The HTTP method is not allowed for this resource."
                    if status == 405
                    else "An unexpected error occurred."
                ),
                "request_id": request.environ.get("request_id"),
            }
        }
        response = jsonify(payload)
        if status == 405:
            allow = next(
                (value for name, value in error.get_headers() if name.lower() == "allow"),
                None,
            )
            if allow is not None:
                response.headers["Allow"] = allow
        return response, status

    @app.errorhandler(SQLAlchemyError)
    def handle_database_error(error: SQLAlchemyError):
        current_app.logger.exception("Database operation failed")
        payload = {
            "error": {
                "type": "api_error",
                "code": "database_unavailable",
                "message": "The database operation could not be completed.",
                "request_id": request.environ.get("request_id"),
            }
        }
        return jsonify(payload), 503

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception):
        current_app.logger.exception("Unhandled API error")
        payload = {
            "error": {
                "type": "api_error",
                "code": "internal_error",
                "message": "An unexpected error occurred.",
                "request_id": request.environ.get("request_id"),
            }
        }
        return jsonify(payload), 500
