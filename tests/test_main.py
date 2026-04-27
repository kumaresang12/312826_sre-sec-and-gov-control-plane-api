"""
Tests for app.main module.
"""
import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient
import jwt as pyjwt


class TestMainModule:
    """Test suite for main module functions."""
    
    def test_get_public_key_for_realm(self):
        """Test getting Keycloak public key for a specific realm."""
        with patch('requests.get') as mock_get:
            mock_response = MagicMock()
            mock_response.json.return_value = {"public_key": "TEST_KEY"}
            mock_response.raise_for_status = MagicMock()
            mock_get.return_value = mock_response
            
            from data.keycloakAdapter import fetch_realm_public_key
            result = fetch_realm_public_key('tenant_a')
            
            assert "BEGIN PUBLIC KEY" in result
            assert "TEST_KEY" in result
            assert "END PUBLIC KEY" in result
    
    def test_setup_app(self):
        """Test app setup configuration."""
        with patch('app.main.get_config') as mock_config, \
             patch('app.main.app.add_middleware'):
            mock_config.return_value = {
                'logLevel': 'INFO',
                'cors': {'origins': ['http://localhost:3000']},
                'apiFeatures': {'enableSecurityHeaders': False}
            }
            
            from app.main import setup_app
            config = setup_app()
            
            assert config is not None
            assert config['logLevel'] == 'INFO'
            assert 'cors' in config
    
    def test_setup_app_with_security_headers(self):
        """Test app setup with security headers enabled."""
        with patch('app.main.get_config') as mock_config, \
             patch('app.main.app.add_middleware'):
            mock_config.return_value = {
                'logLevel': 'INFO',
                'cors': {'origins': ['*']},
                'apiFeatures': {
                    'enableSecurityHeaders': True,
                    'securityHeaders': {
                        'defaultHeaders': {
                            'X-Frame-Options': 'DENY'
                        }
                    }
                }
            }
            
            from app.main import setup_app
            config = setup_app()
            
            assert config['apiFeatures']['enableSecurityHeaders'] is True


class TestMainAPI:
    """Test suite for FastAPI endpoints."""
    
    @pytest.fixture
    def client(self):
        """Create test client with mocked dependencies."""
        with patch('app.main.fetch_realm_public_key') as mock_key, \
             patch('app.config.get_config') as mock_config, \
             patch('app.main.validate_issuer') as mock_validate:
            
            mock_key.return_value = "-----BEGIN PUBLIC KEY-----\nMOCK_KEY\n-----END PUBLIC KEY-----"
            mock_validate.return_value = True  # Always allow issuer in tests
            mock_config.return_value = {
                'logLevel': 'INFO',
                'cors': {'origins': ['*']},
                'apiFeatures': {'enableSecurityHeaders': False},
                'keycloak': {
                    'url': 'https://test.com',
                    'realm': 'test-realm'
                },
                'opa': {'url': 'http://opa:8181', 'authzPolicy': '/v1/data/authz/decision'}
            }
            
            # Import after mocking
            from app.main import app
            return TestClient(app)
    
    @pytest.fixture
    def valid_token(self):
        """Generate a valid test token."""
        return "Bearer eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.test.signature"
    
    def test_evaluate_authorization_success(self, client, valid_token, sample_authorization_request, trace_headers):
        """Test successful authorization evaluation."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_service:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/tenant_a",
                "preferred_username": "test.user",
                "realm_access": {"roles": ["admin"]}
            }
            
            mock_service.return_value = {
                "decision": "allow",
                "reasons": [],
                "tenant_id": "test",
                "policy_version": "v1.0.0",
                "timestamp": 1738604399000000000
            }
            
            response = client.post(
                "/v1/policies/decide",
                json=sample_authorization_request,
                headers={**trace_headers, "Authorization": valid_token}
            )
            
            assert response.status_code == 200
            data = response.json()
            assert data["result"]["decision"] == "allow"
            assert data["result"]["tenant_id"] == "test"
            assert response.headers.get("x-trace-id") == trace_headers["x-trace-id"]
    
    def test_evaluate_authorization_deny(self, client, valid_token, sample_authorization_request, trace_headers):
        """Test authorization denial."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_service:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/tenant_a",
                "preferred_username": "test.user",
                "realm_access": {"roles": ["user"]}
            }
            
            mock_service.return_value = {
                "decision": "deny",
                "reasons": [{"code": "ACCESS_DENIED", "message": "Insufficient permissions"}],
                "tenant_id": "test",
                "policy_version": "v1.0.0",
                "timestamp": 1738604399000000000
            }
            
            response = client.post(
                "/v1/policies/decide",
                json=sample_authorization_request,
                headers={**trace_headers, "Authorization": valid_token}
            )
            
            assert response.status_code == 403
            assert response.headers.get("x-trace-id") == trace_headers["x-trace-id"]
    
    def test_evaluate_authorization_missing_token(self, client, sample_authorization_request, trace_headers):
        """Test authorization without token."""
        response = client.post(
            "/v1/policies/decide",
            json=sample_authorization_request,
            headers=trace_headers
        )
        
        assert response.status_code == 403
    
    def test_evaluate_authorization_invalid_token(self, client, sample_authorization_request, trace_headers):
        """Test authorization with invalid token."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.side_effect = pyjwt.InvalidTokenError("Invalid token")
            
            response = client.post(
                "/v1/policies/decide",
                json=sample_authorization_request,
                headers={**trace_headers, "Authorization": "Bearer invalid.token.here"}
            )
            
            assert response.status_code == 401
    
    def test_evaluate_authorization_expired_token(self, client, sample_authorization_request, trace_headers):
        """Test authorization with expired token."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.side_effect = pyjwt.ExpiredSignatureError("Token expired")
            
            response = client.post(
                "/v1/policies/decide",
                json=sample_authorization_request,
                headers={**trace_headers, "Authorization": "Bearer expired.token.here"}
            )
            
            assert response.status_code == 401
    
    def test_evaluate_authorization_missing_api_field(self, client, valid_token, trace_headers):
        """Test authorization with missing API field."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/tenant_a",
                "preferred_username": "test.user"
            }
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {}},
                headers={**trace_headers, "Authorization": valid_token}
            )
            
            assert response.status_code == 400
    
    def test_evaluate_authorization_missing_uri_verb(self, client, valid_token, trace_headers):
        """Test authorization with missing URI and verb."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/tenant_a",
                "preferred_username": "test.user"
            }
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {}}},
                headers={**trace_headers, "Authorization": valid_token}
            )
            
            assert response.status_code == 400
    
    def test_evaluate_authorization_invalid_verb(self, client, valid_token, trace_headers):
        """Test authorization with invalid HTTP verb."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/tenant_a",
                "preferred_username": "test.user"
            }
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "INVALID"}}},
                headers={**trace_headers, "Authorization": valid_token}
            )
            
            assert response.status_code == 400
    
    def test_health_check_success(self, client):
        """Test successful health check."""
        with patch('service.authorizationService.health_check_service') as mock_health:
            mock_health.return_value = {
                "status": "healthy",
                "timestamp": 1738604399000000000,
                "dependencies": {
                    "opa": "up",
                    "jwt_mapper": "up"
                }
            }
            
            response = client.get("/v1/policies/health")
            
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "healthy"
    
    def test_health_check_degraded(self, client):
        """Test degraded health check."""
        with patch('service.authorizationService.health_check_service') as mock_health:
            mock_health.return_value = {
                "status": "unhealthy",
                "timestamp": 1738604399000000000,
                "dependencies": {
                    "opa": "down",
                    "jwt_mapper": "up"
                }
            }
            
            response = client.get("/v1/policies/health")
            
            assert response.status_code == 503
    
    def test_token_missing_issuer(self, client, sample_authorization_request, trace_headers):
        """Test token verification with missing issuer claim."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            # Token without issuer claim
            mock_decode.return_value = {
                "sub": "user123",
                "preferred_username": "test.user"
            }
            
            response = client.post(
                "/v1/policies/decide",
                json=sample_authorization_request,
                headers={**trace_headers, "Authorization": "Bearer valid.token.here"}
            )
            
            assert response.status_code == 401
    
    def test_token_invalid_realm_format(self, client, sample_authorization_request, trace_headers):
        """Test token verification with invalid realm format in issuer."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('app.main.extract_realm_from_issuer') as mock_extract:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/invalid",
                "sub": "user123"
            }
            # Simulate failed realm extraction
            mock_extract.return_value = "unknown"
            
            response = client.post(
                "/v1/policies/decide",
                json=sample_authorization_request,
                headers={**trace_headers, "Authorization": "Bearer valid.token.here"}
            )
            
            assert response.status_code == 401
    
    def test_token_public_key_fetch_failure(self, client, sample_authorization_request, trace_headers):
        """Test token verification with public key fetch failure."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('app.main.fetch_realm_public_key') as mock_get_key:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/tenant_a",
                "sub": "user123"
            }
            # Simulate public key fetch failure
            mock_get_key.side_effect = Exception("Connection error")
            
            response = client.post(
                "/v1/policies/decide",
                json=sample_authorization_request,
                headers={**trace_headers, "Authorization": "Bearer valid.token.here"}
            )
            
            assert response.status_code == 401


class TestDocsEndpoints:
    """Test suite for /docs and /openapi.yaml endpoints."""

    @pytest.fixture
    def client(self):
        """Create test client."""
        from app.main import app
        return TestClient(app)

    def test_docs_returns_html(self, client, tmp_path, monkeypatch):
        """GET /docs returns 200 with text/html content type."""
        spec_file = tmp_path / "api-spec.yaml"
        spec_file.write_text("openapi: 3.0.3\ninfo:\n  title: Test\n  version: 1.0.0\npaths: {}\n")

        import app.main as main_module
        monkeypatch.setattr(main_module, "_SPEC_PATH", spec_file)

        response = client.get("/docs")

        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "swagger-ui" in response.text.lower()
        assert "/openapi.yaml" in response.text

    def test_docs_contains_swagger_ui_bundle(self, client, tmp_path, monkeypatch):
        """GET /docs response includes the Swagger UI bundle script tag and does
        not reference the standalone preset (which requires a separate script that
        is not loaded and would cause a runtime error in the browser)."""
        spec_file = tmp_path / "api-spec.yaml"
        spec_file.write_text("openapi: 3.0.3\ninfo:\n  title: Test\n  version: 1.0.0\npaths: {}\n")

        import app.main as main_module
        monkeypatch.setattr(main_module, "_SPEC_PATH", spec_file)

        response = client.get("/docs")

        assert "swagger-ui-bundle.js" in response.text
        # The standalone preset script is not loaded, so it must not be referenced
        # in the JS config either — referencing it without the script causes a
        # runtime ReferenceError and breaks /docs in the browser.
        assert "swagger-ui-standalone-preset.js" not in response.text
        assert "SwaggerUIStandalonePreset" not in response.text

    def test_openapi_yaml_returns_spec(self, client, tmp_path, monkeypatch):
        """GET /openapi.yaml returns 200 with the spec file contents."""
        spec_content = "openapi: 3.0.3\ninfo:\n  title: Test API\n  version: 1.0.0\npaths: {}\n"
        spec_file = tmp_path / "api-spec.yaml"
        spec_file.write_text(spec_content)

        import app.main as main_module
        monkeypatch.setattr(main_module, "_SPEC_PATH", spec_file)

        response = client.get("/openapi.yaml")

        assert response.status_code == 200
        assert "openapi" in response.text
        assert "Test API" in response.text

    def test_openapi_yaml_missing_file_returns_500(self, client, tmp_path, monkeypatch):
        """GET /openapi.yaml returns 500 when api-spec.yaml does not exist."""
        import app.main as main_module
        from pathlib import Path as FilePath
        monkeypatch.setattr(main_module, "_SPEC_PATH", FilePath(tmp_path / "missing.yaml"))

        response = client.get("/openapi.yaml")

        assert response.status_code == 500
