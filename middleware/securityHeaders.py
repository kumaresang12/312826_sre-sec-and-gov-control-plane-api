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
    
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        
        # Add security headers to response
        for header, value in self.headers.items():
            response.headers[header] = value
        
        logger.debug(f"Added security headers to response for {request.url.path}")
        return response
