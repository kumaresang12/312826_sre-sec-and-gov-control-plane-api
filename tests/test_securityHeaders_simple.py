"""
Simple tests for middleware.securityHeaders module (non-async).
"""
import pytest
from unittest.mock import MagicMock


class TestSecurityHeadersMiddlewareSimple:
    """Simple test suite for security headers middleware without async complexity."""
    
    def test_middleware_initialization(self):
        """Test middleware initialization with headers."""
        from middleware.securityHeaders import SecurityHeadersMiddleware
        
        app = MagicMock()
        headers = {
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-cache, no-store"
        }
        
        middleware = SecurityHeadersMiddleware(app, headers=headers)
        
        assert middleware.headers == headers
        assert "X-Frame-Options" in middleware.headers
        assert middleware.headers["X-Frame-Options"] == "DENY"
    
    def test_middleware_with_empty_headers(self):
        """Test middleware initialization with empty headers."""
        from middleware.securityHeaders import SecurityHeadersMiddleware
        
        app = MagicMock()
        headers = {}
        
        middleware = SecurityHeadersMiddleware(app, headers=headers)
        
        assert middleware.headers == {}
    
    def test_middleware_with_all_security_headers(self):
        """Test middleware with all common security headers."""
        from middleware.securityHeaders import SecurityHeadersMiddleware
        
        app = MagicMock()
        headers = {
            "Cache-Control": "no-cache, no-store",
            "Content-Security-Policy": "default-src 'self'",
            "Content-Type": "application/json",
            "Strict-Transport-Security": "max-age=31536000; includeSubdomains; preload",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "X-XSS-Protection": "1"
        }
        
        middleware = SecurityHeadersMiddleware(app, headers=headers)
        
        assert len(middleware.headers) == 7
        assert middleware.headers["Cache-Control"] == "no-cache, no-store"
        assert middleware.headers["Content-Security-Policy"] == "default-src 'self'"
        assert middleware.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubdomains; preload"
    
    def test_middleware_headers_attribute_type(self):
        """Test that middleware headers attribute is a dictionary."""
        from middleware.securityHeaders import SecurityHeadersMiddleware
        
        app = MagicMock()
        headers = {"X-Test": "value"}
        
        middleware = SecurityHeadersMiddleware(app, headers=headers)
        
        assert isinstance(middleware.headers, dict)
    
    def test_middleware_app_reference(self):
        """Test that middleware maintains reference to app."""
        from middleware.securityHeaders import SecurityHeadersMiddleware
        
        app = MagicMock()
        headers = {"X-Test": "value"}
        
        middleware = SecurityHeadersMiddleware(app, headers=headers)
        
        # The middleware should have the app reference
        assert middleware.app is not None
