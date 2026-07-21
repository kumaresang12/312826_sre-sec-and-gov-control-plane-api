from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response
import logging

logger = logging.getLogger(__name__)

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """
    Middleware to add security headers to all responses.
    
    Adds mandatory security headers including Cache-Control, CSP, HSTS, etc.
    """
    
    def __init__(self, app, headers: dict):
        super().__init__(app)
        self.headers = headers
        logger.info("Security headers middleware initialized")
    
    _DOCS_PATHS = {"/docs", "/openapi.yaml", "/static/swagger-init.js"}
    _DOCS_PATH_PREFIXES = ("/swagger-static/",)

    # Headers that conflict with Swagger UI CDN assets or YAML content-type serving.
    # All other configured headers (HSTS, X-Frame-Options, X-Content-Type-Options, etc.)
    # are still applied to docs/spec endpoints.
    _DOCS_INCOMPATIBLE_HEADERS = frozenset({
        "content-security-policy",
        "content-security-policy-report-only",
        "content-type",
    })

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        is_docs_path = request.url.path in self._DOCS_PATHS or request.url.path.startswith(self._DOCS_PATH_PREFIXES)

        for header, value in self.headers.items():
            # On docs/spec paths, omit only the headers that break CDN assets or
            # override the response content-type; keep HSTS, nosniff, framing
            # controls, and all other safe headers.
            if is_docs_path and header.lower() in self._DOCS_INCOMPATIBLE_HEADERS:
                logger.debug(
                    "Skipping header '%s' for docs path %s", header, request.url.path
                )
                continue
            response.headers[header] = value

        logger.debug(f"Added security headers to response for {request.url.path}")
        return response
