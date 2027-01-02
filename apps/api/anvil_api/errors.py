"""Unified API error envelope: {"error": {"code": "...", "message": "..."}}.

X-Request-ID is returned in the response header (not body) so identical
auth failures stay byte-identical.
"""

import logging
import re
import uuid
from contextvars import ContextVar
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger(__name__)

REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID: ContextVar[str] = ContextVar("request_id", default="-")
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def install_request_id_log_factory():
    factory = logging.getLogRecordFactory()
    def record_factory(*args, **kwargs):
        record = factory(*args, **kwargs)
        record.request_id = _REQUEST_ID.get()
        return record
    logging.setLogRecordFactory(record_factory)


# Codes for the statuses FastAPI and Starlette raise on their own, where no
# router chose one. A bare status number is not something a client can branch on.
DEFAULT_CODES = {
    400: "bad_request",
    401: "unauthenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    422: "invalid_request",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
}


def request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "-")


def error_body(code: str, message: str, **extra: Any) -> dict:
    return {"error": {"code": code, "message": message, **extra}}


def _error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    headers: dict | None = None,
    **extra: Any,
) -> JSONResponse:
    """Attach X-Request-ID here because unhandled exceptions bypass middleware."""
    merged = dict(headers or {})
    merged[REQUEST_ID_HEADER] = request_id(request)
    return JSONResponse(
        status_code=status, content=error_body(code, message, **extra), headers=merged
    )


def _from_detail(status: int, detail: Any) -> tuple[str, str, dict]:
    if isinstance(detail, dict):
        code = str(detail.get("code") or DEFAULT_CODES.get(status, "error"))
        message = str(detail.get("message") or "")
        extra = {k: v for k, v in detail.items() if k not in ("code", "message")}
        return code, message, extra
    return DEFAULT_CODES.get(status, "error"), str(detail or ""), {}


def install(app: FastAPI) -> None:
    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        """Honour an inbound id so a trace through a proxy keeps one identifier,
        but bound its length — this value ends up in log lines."""
        incoming = (request.headers.get(REQUEST_ID_HEADER) or "").strip()
        request.state.request_id = incoming if _SAFE_REQUEST_ID.match(incoming) else str(uuid.uuid4())
        token = _REQUEST_ID.set(request.state.request_id)
        try:
            response = await call_next(request)
        finally:
            _REQUEST_ID.reset(token)
        response.headers[REQUEST_ID_HEADER] = request.state.request_id
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        code, message, extra = _from_detail(exc.status_code, exc.detail)
        return _error_response(
            request,
            exc.status_code,
            code,
            message,
            # Preserve WWW-Authenticate (401) and Retry-After (429) headers.
            headers=getattr(exc, "headers", None),
            **extra,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        fields = [
            {
                "path": ".".join(str(p) for p in err.get("loc", ())),
                "message": err.get("msg", ""),
                "type": err.get("type", ""),
            }
            # Cap field list so malformed batches don't amplify response size.
            for err in exc.errors()[:20]
        ]
        return _error_response(
            request,
            422,
            "invalid_request",
            "Request body or parameters failed validation",
            fields=fields,
            field_count=len(exc.errors()),
        )

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        token = _REQUEST_ID.set(request_id(request))
        try:
            log.exception(
                "unhandled error on %s %s (request_id=%s)",
                request.method, request.url.path, request_id(request),
            )
        finally:
            _REQUEST_ID.reset(token)
        return _error_response(
            request,
            500,
            "internal_error",
            "Something went wrong on our side. Quote the X-Request-ID header "
            "if you report this.",
        )
