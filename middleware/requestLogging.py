import time
import logging
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

logger = logging.getLogger(__name__)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Logs every request/response with method, path, status, duration, and trace correlation IDs."""

    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        trace_id = request.headers.get("x-trace-id", "-")
        request_id = request.headers.get("x-request-id", "-")

        response = await call_next(request)

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        status = response.status_code

        log_level = logging.WARNING if status >= 400 else logging.INFO
        logger.log(
            log_level,
            "%s %s %s %.2fms",
            request.method,
            request.url.path,
            status,
            duration_ms,
            extra={
                "http.method": request.method,
                "http.path": request.url.path,
                "http.status_code": status,
                "http.duration_ms": duration_ms,
                "x-trace-id": trace_id,
                "x-request-id": request_id,
            },
        )
        return response
