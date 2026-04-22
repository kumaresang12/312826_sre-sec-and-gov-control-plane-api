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
    
    _DOCS_PATHS = {"/docs", "/openapi.yaml"}

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        # Skip all security headers for docs/spec endpoints — applying CSP or
        # Content-Type overrides would break Swagger UI CDN assets and YAML serving.
        if request.url.path in self._DOCS_PATHS:
            logger.debug(f"Skipping security headers for docs path {request.url.path}")
            return response

        for header, value in self.headers.items():
            response.headers[header] = value

        logger.debug(f"Added security headers to response for {request.url.path}")
        return response
