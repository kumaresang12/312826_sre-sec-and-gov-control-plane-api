"""
Tests for app.main module.
"""
import pytest
from unittest.mock import patch, MagicMock, AsyncMock
from fastapi.testclient import TestClient
import jwt as pyjwt


class TestMainModule:
    """Test suite for main module functions."""

    def test_validate_metadata_block_accepts_nested_metadata(self):
        """Metadata validation should accept nested objects and mixed arrays."""
        from app.main import validate_metadata_block

        metadata = {
            "customer": {
                "firstName": "John",
                "userId": "user-789"
            },
            "orderDate": "2025-03-15T00:00:00Z",
            "approvedAt": "2025-03-15T08:00:00+08:00",
            "amount": 99.99,
            "items": [
                {"productId": "P001", "qty": 1},
                "note"
            ]
        }

        result = validate_metadata_block(metadata)

        assert result == metadata

    def test_validate_metadata_block_rejects_attribute_count_overflow(self):
        """Nested object members outside arrays should count toward the metadata attribute limit."""
        from app.main import validate_metadata_block

        metadata = {
            "parent": {
                "a": 1,
                "b": 2,
            }
        }

        from fastapi import HTTPException
        with patch("app.main.get_config", return_value={"metadataValidation": {"maxAttributes": 2}}):
            with pytest.raises(HTTPException) as exc_info:
                validate_metadata_block(metadata)

        assert exc_info.value.status_code == 400
        assert "attribute count" in exc_info.value.detail.lower()
        assert "2" in exc_info.value.detail

    def test_validate_metadata_block_does_not_count_array_members_toward_attribute_limit(self):
        """Objects nested inside arrays should still validate but should not increase attribute count."""
        from app.main import validate_metadata_block

        metadata = {
            "items": [
                {"productId": "P001", "qty": 1},
                {"productId": "P002", "qty": 2},
            ]
        }

        with patch("app.main.get_config", return_value={"metadataValidation": {"maxAttributes": 1}}):
            result = validate_metadata_block(metadata)

        assert result == metadata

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
                'cors': {'origins': ['http://localhost:3000']},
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

    def test_setup_app_rejects_wildcard_origins(self):
        """setup_app() must raise ValueError when CORS_ORIGINS contains '*'."""
        with patch('app.main.get_config') as mock_config, \
             patch('app.main.app.add_middleware'):
            mock_config.return_value = {
                'logLevel': 'INFO',
                'cors': {'origins': ['*']},
                'apiFeatures': {'enableSecurityHeaders': False},
            }
            from app.main import setup_app
            with pytest.raises(ValueError, match="Wildcard"):
                setup_app()

    def test_setup_app_rejects_non_list_origins(self):
        """setup_app() must raise ValueError when CORS_ORIGINS is a bare string.

        json.loads() on a malformed env var like CORS_ORIGINS='"https://x.com"'
        produces a str rather than a list, which would silently bypass the
        wildcard check and be iterated as characters by CORSMiddleware.
        """
        with patch('app.main.get_config') as mock_config, \
             patch('app.main.app.add_middleware'):
            mock_config.return_value = {
                'logLevel': 'INFO',
                'cors': {'origins': 'https://example.com'},
                'apiFeatures': {'enableSecurityHeaders': False},
            }
            from app.main import setup_app
            with pytest.raises(ValueError, match="JSON array"):
                setup_app()


class TestMainAPI:
    """Test suite for FastAPI endpoints."""
    
    @pytest.fixture
    def client(self):
        """Create test client with mocked dependencies."""
        with patch('app.config.get_config') as mock_app_config, \
             patch('app.main.fetch_realm_public_key') as mock_key, \
             patch('config.config.get_config') as mock_config, \
             patch('app.main.validate_issuer') as mock_validate:
            
            mock_key.return_value = "-----BEGIN PUBLIC KEY-----\nMOCK_KEY\n-----END PUBLIC KEY-----"
            mock_validate.return_value = True  # Always allow issuer in tests
            mock_app_config.return_value = {
                'postgres': {'tables': {'waivers': 'waivers'}},
            }
            mock_config.return_value = {
                'logLevel': 'INFO',
                'cors': {'origins': ['http://localhost:3000']},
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
        
        assert response.status_code == 401
    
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


class TestInputValidation:
    """Test suite for strict input validation per api-spec.yaml schema."""

    @pytest.fixture
    def client(self):
        """Create test client with mocked dependencies."""
        with patch('app.config.get_config') as mock_app_config, \
             patch('app.main.fetch_realm_public_key') as mock_key, \
             patch('config.config.get_config') as mock_config, \
             patch('app.main.validate_issuer') as mock_validate:
            mock_key.return_value = "-----BEGIN PUBLIC KEY-----\nMOCK_KEY\n-----END PUBLIC KEY-----"
            mock_validate.return_value = True
            mock_app_config.return_value = {
                'postgres': {'tables': {'waivers': 'waivers'}},
            }
            mock_config.return_value = {
                'logLevel': 'INFO',
                'cors': {'origins': ['http://localhost:3000']},
                'apiFeatures': {'enableSecurityHeaders': False},
                'keycloak': {'url': 'https://test.com', 'realm': 'test-realm'},
                'opa': {'url': 'http://opa:8181', 'authzPolicy': '/v1/data/authz/decision'}
            }
            from app.main import app
            yield TestClient(app)

    @pytest.fixture
    def valid_token(self):
        return "Bearer eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.test.signature"

    @pytest.fixture
    def authed_decode(self):
        """Shared mock for a valid authenticated decode."""
        return {
            "iss": "https://test.com/realms/tenant_a",
            "preferred_username": "test.user",
            "realm_access": {"roles": ["admin"]}
        }

    def _make_request(self, client, valid_token, trace_headers, authed_decode, body):
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            return client.post(
                "/v1/policies/decide",
                json=body,
                headers={**trace_headers, "Authorization": valid_token}
            )

    # ── Empty / missing context ──────────────────────────────────────────────

    def test_empty_data_no_context_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """data object present but no recognised context key → 400."""
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, {"data": {}})
        assert resp.status_code == 400
        assert resp.json()["error"] == "BAD_REQUEST"

    def test_data_with_only_classification_no_context_400(self, client, valid_token, trace_headers, authed_decode):
        """classification_context alone (no api/graphql/agent/connector/tool) → 400."""
        body = {"data": {"classification_context": {"data_class": "public"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400

    # ── API context validation ───────────────────────────────────────────────

    def test_api_missing_uri_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """api context without uri → 400."""
        body = {"data": {"api": {"verb": "GET"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400

    def test_api_missing_verb_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """api context without verb → 400."""
        body = {"data": {"api": {"uri": "/api/v1/users"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400

    def test_api_invalid_verb_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """api context with invalid HTTP verb → 400."""
        body = {"data": {"api": {"uri": "/api/v1/users", "verb": "CONNECT"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "Invalid HTTP verb" in resp.json()["message"]

    def test_api_uri_without_leading_slash_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """api.uri not starting with '/' → 400."""
        body = {"data": {"api": {"uri": "api/v1/users", "verb": "GET"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "'/'" in resp.json()["message"]

    def test_api_valid_passes_validation(self, client, valid_token, trace_headers, authed_decode):
        """Valid api context passes validation gate (reaches service layer)."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {
                "decision": "allow",
                "reasons": [],
                "waivers_applied": [],
                "tenant_id": "tenant_a",
                "policy_version": "v1.0.0",
                "timestamp": 1000000000
            }
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/api/v1/users", "verb": "GET"}}},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200

    # ── GraphQL context validation ───────────────────────────────────────────

    def test_graphql_missing_type_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """graphql context without type → 400."""
        body = {"data": {"graphql": {"operation": "getUsers"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400

    def test_graphql_missing_operation_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """graphql context without operation → 400."""
        body = {"data": {"graphql": {"type": "query"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400

    def test_graphql_invalid_type_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """graphql context with invalid type value → 400."""
        body = {"data": {"graphql": {"type": "subscribe", "operation": "onUpdate"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "GraphQL type" in resp.json()["message"]

    # ── Agent context validation ─────────────────────────────────────────────

    def test_agent_missing_agent_id_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """agent context without agent_id → 400."""
        body = {"data": {"agent": {}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "agent_id" in resp.json()["message"]

    def test_agent_tools_not_array_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """agent.tools is a string instead of array → 400."""
        body = {"data": {"agent": {"agent_id": "my-agent", "tools": "tool-abc"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "tools" in resp.json()["message"]

    def test_agent_connectors_not_array_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """agent.connectors is not an array → 400."""
        body = {"data": {"agent": {"agent_id": "my-agent", "connectors": "conn-abc"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "connectors" in resp.json()["message"]

    def test_agent_valid_context_passes_validation(self, client, valid_token, trace_headers, authed_decode):
        """Valid agent context (with tools and connectors arrays) passes validation."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {
                "decision": "allow",
                "reasons": [],
                "waivers_applied": [],
                "tenant_id": "tenant_a",
                "policy_version": "v1.0.0",
                "timestamp": 1000000000
            }
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"agent": {
                    "agent_id": "canvas-design-assistant",
                    "tools": ["tool-image-gen"],
                    "connectors": ["connector-asset-store"]
                }}},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200

    # ── Connector context validation ─────────────────────────────────────────

    def test_connector_missing_connector_id_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """connector context without connector_id → 400."""
        body = {"data": {"connector": {"action": "read"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "connector_id" in resp.json()["message"]

    def test_connector_invalid_action_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """connector.action with invalid value → 400."""
        body = {"data": {"connector": {"connector_id": "conn-abc", "action": "delete"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "connector.action" in resp.json()["message"]

    def test_connector_valid_context_passes_validation(self, client, valid_token, trace_headers, authed_decode):
        """Valid connector context passes validation gate."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {
                "decision": "allow",
                "reasons": [],
                "waivers_applied": [],
                "tenant_id": "tenant_a",
                "policy_version": "v1.0.0",
                "timestamp": 1000000000
            }
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"connector": {"connector_id": "connector-asset-store", "action": "read"},
                               "region": "us-east-1",
                               "classification_context": {"data_class": "confidential"}}},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200

    # ── Tool context validation ──────────────────────────────────────────────

    def test_tool_missing_tool_id_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """tool context without tool_id → 400."""
        body = {"data": {"tool": {"action": "execute"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "tool_id" in resp.json()["message"]

    def test_tool_invalid_action_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """tool.action with invalid value → 400."""
        body = {"data": {"tool": {"tool_id": "tool-abc", "action": "run"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "tool.action" in resp.json()["message"]

    def test_tool_valid_context_passes_validation(self, client, valid_token, trace_headers, authed_decode):
        """Valid tool context passes validation gate."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {
                "decision": "allow",
                "reasons": [],
                "waivers_applied": [],
                "tenant_id": "tenant_a",
                "policy_version": "v1.0.0",
                "timestamp": 1000000000
            }
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"tool": {"tool_id": "tool-image-gen", "action": "execute"}}},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200

    # ── classification_context validation ────────────────────────────────────

    def test_invalid_data_class_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """classification_context.data_class with invalid value → 400."""
        body = {"data": {
            "api": {"uri": "/api/v1/users", "verb": "GET"},
            "classification_context": {"data_class": "top-secret"}
        }}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "data_class" in resp.json()["message"] or "classification" in resp.json()["message"]

    def test_valid_classification_passes(self, client, valid_token, trace_headers, authed_decode):
        """Valid classification values: public, confidential, restricted all pass."""
        for data_class in ["public", "confidential", "restricted"]:
            with patch('jwt.decode') as mock_decode, \
                 patch('jwt.get_unverified_header') as mock_header, \
                 patch('app.main.validate_issuer') as mock_validate, \
                 patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
                mock_validate.return_value = True
                mock_header.return_value = {"alg": "RS256"}
                mock_decode.return_value = authed_decode
                mock_svc.return_value = {
                    "decision": "allow", "reasons": [], "waivers_applied": [],
                    "tenant_id": "tenant_a", "policy_version": "v1.0.0", "timestamp": 1000000000
                }
                resp = client.post(
                    "/v1/policies/decide",
                    json={"data": {
                        "api": {"uri": "/api/v1/users", "verb": "GET"},
                        "classification_context": {"data_class": data_class}
                    }},
                    headers={**trace_headers, "Authorization": valid_token}
                )
            assert resp.status_code == 200, f"Expected 200 for data_class={data_class}"

    # ── Response format ──────────────────────────────────────────────────────

    def test_response_includes_waivers_applied(self, client, valid_token, trace_headers, authed_decode):
        """Allow response must include waivers_applied field (required by api spec)."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {
                "decision": "allow",
                "reasons": [],
                "waivers_applied": [],
                "tenant_id": "tenant_a",
                "policy_version": "v1.0.0",
                "timestamp": 1000000000
            }
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/api/v1/users", "verb": "GET"}}},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200
        result = resp.json()["result"]
        assert "waivers_applied" in result
        assert isinstance(result["waivers_applied"], list)

    def test_active_waivers_response_omits_null_scope_fields(self, client, valid_token, trace_headers, authed_decode):
        """GET /v1/waivers:active should not serialize null scope fields."""
        from datetime import datetime, timezone
        from schemas.waivers import ActiveWaiverItem, ActiveWaiverScope, ActiveWaiversResponse

        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('app.main.authorize_request', new_callable=AsyncMock) as mock_authorize, \
             patch('service.activeWaiversService.get_active_waivers') as mock_service:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_authorize.return_value = None
            mock_service.return_value = ActiveWaiversResponse(
                waivers=[
                    ActiveWaiverItem(
                        waiver_id="waiver-1",
                        scope=ActiveWaiverScope(
                            tenant_id="tenant_a",
                            resource_type="connector",
                            resource_id="sfdc-connector-v2",
                            action="execute",
                            model_id=None,
                            usage_type=None,
                            classification=None,
                            region=None,
                        ),
                        expires_at=datetime(2099, 4, 1, tzinfo=timezone.utc),
                    )
                ],
                count=1,
                sync_timestamp=datetime(2099, 4, 1, tzinfo=timezone.utc),
            )

            resp = client.get(
                "/v1/waivers:active",
                headers={**trace_headers, "Authorization": valid_token},
            )

        assert resp.status_code == 200
        scope = resp.json()["waivers"][0]["scope"]
        assert "model_id" not in scope
        assert "usage_type" not in scope
        assert "classification" not in scope
        assert "region" not in scope

    # ── Resource validation ──────────────────────────────────────────────────

    def test_resource_non_object_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """data.resource as non-object → 400."""
        body = {"data": {"api": {"uri": "/api/v1/users", "verb": "GET"}, "resource": "us-east-1"}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "resource" in resp.json()["message"]

    def test_resource_target_region_non_string_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """data.resource.target_region as non-string → 400."""
        body = {"data": {"api": {"uri": "/api/v1/users", "verb": "GET"}, "resource": {"target_region": 123}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "target_region" in resp.json()["message"]

    def test_resource_target_region_empty_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """data.resource.target_region as empty string → 400."""
        body = {"data": {"api": {"uri": "/api/v1/users", "verb": "GET"}, "resource": {"target_region": ""}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "target_region" in resp.json()["message"]

    # ── GraphQL operation non-empty ──────────────────────────────────────────

    def test_graphql_empty_operation_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """graphql.operation as empty string → 400."""
        body = {"data": {"graphql": {"type": "query", "operation": ""}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "operation" in resp.json()["message"]

    def test_graphql_whitespace_operation_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """graphql.operation as whitespace-only string → 400."""
        body = {"data": {"graphql": {"type": "query", "operation": "   "}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "operation" in resp.json()["message"]

    # ── Agent source_agent_id and array item validation ──────────────────────

    def test_agent_source_agent_id_empty_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """agent.source_agent_id as empty string → 400."""
        body = {"data": {"agent": {"agent_id": "my-agent", "source_agent_id": ""}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "source_agent_id" in resp.json()["message"]

    def test_agent_source_agent_id_non_string_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """agent.source_agent_id as non-string → 400."""
        body = {"data": {"agent": {"agent_id": "my-agent", "source_agent_id": 123}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "source_agent_id" in resp.json()["message"]

    def test_agent_tools_empty_string_item_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """agent.tools with empty string item → 400."""
        body = {"data": {"agent": {"agent_id": "my-agent", "tools": ["tool-a", ""]}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "tools" in resp.json()["message"]

    def test_agent_tools_non_string_item_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """agent.tools with non-string item → 400."""
        body = {"data": {"agent": {"agent_id": "my-agent", "tools": ["tool-a", 123]}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "tools" in resp.json()["message"]

    def test_agent_connectors_empty_string_item_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """agent.connectors with empty string item → 400."""
        body = {"data": {"agent": {"agent_id": "my-agent", "connectors": ["conn-a", ""]}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "connectors" in resp.json()["message"]

    def test_agent_whitespace_agent_id_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """agent.agent_id as whitespace-only → 400."""
        body = {"data": {"agent": {"agent_id": "   "}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "agent_id" in resp.json()["message"]

    # ── Connector / Tool whitespace ID validation ────────────────────────────

    def test_connector_whitespace_id_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """connector.connector_id as whitespace-only → 400."""
        body = {"data": {"connector": {"connector_id": "   "}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "connector_id" in resp.json()["message"]

    def test_tool_whitespace_id_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """tool.tool_id as whitespace-only → 400."""
        body = {"data": {"tool": {"tool_id": "   "}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "tool_id" in resp.json()["message"]

    # ── Model context validation ─────────────────────────────────────────────

    def test_model_missing_model_id_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """model context without model_id → 400."""
        body = {"data": {"model": {"usage_type": "chat"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "model_id" in resp.json()["message"]

    def test_model_whitespace_model_id_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """model.model_id as whitespace-only → 400."""
        body = {"data": {"model": {"model_id": "   "}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "model_id" in resp.json()["message"]

    def test_model_invalid_usage_type_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """model.usage_type with invalid value → 400."""
        body = {"data": {"model": {"model_id": "gpt-4o", "usage_type": "training"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "usage_type" in resp.json()["message"]

    def test_model_non_object_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """model as non-object → 400."""
        body = {"data": {"model": "gpt-4o"}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "model" in resp.json()["message"]

    def test_model_valid_context_passes_validation(self, client, valid_token, trace_headers, authed_decode):
        """Valid model context passes validation gate."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {
                "decision": "allow",
                "reasons": [],
                "waivers_applied": [],
                "tenant_id": "tenant_a",
                "policy_version": "v1.0.0",
                "timestamp": 1000000000
            }
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"model": {"model_id": "gpt-4o", "usage_type": "chat"}}},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200

    def test_model_valid_without_usage_type_passes(self, client, valid_token, trace_headers, authed_decode):
        """Model context without usage_type (optional) passes validation."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {
                "decision": "allow",
                "reasons": [],
                "waivers_applied": [],
                "tenant_id": "tenant_a",
                "policy_version": "v1.0.0",
                "timestamp": 1000000000
            }
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"model": {"model_id": "gpt-4o"}}},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200

    def test_model_all_valid_usage_types_pass(self, client, valid_token, trace_headers, authed_decode):
        """All valid usage_type values pass validation."""
        for usage_type in ["chat", "summarization", "embeddings", "image_generation"]:
            with patch('jwt.decode') as mock_decode, \
                 patch('jwt.get_unverified_header') as mock_header, \
                 patch('app.main.validate_issuer') as mock_validate, \
                 patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
                mock_validate.return_value = True
                mock_header.return_value = {"alg": "RS256"}
                mock_decode.return_value = authed_decode
                mock_svc.return_value = {
                    "decision": "allow", "reasons": [], "waivers_applied": [],
                    "tenant_id": "tenant_a", "policy_version": "v1.0.0", "timestamp": 1000000000
                }
                resp = client.post(
                    "/v1/policies/decide",
                    json={"data": {"model": {"model_id": "gpt-4o", "usage_type": usage_type}}},
                    headers={**trace_headers, "Authorization": valid_token}
                )
            assert resp.status_code == 200, f"Expected 200 for usage_type={usage_type}"

    # ── access_context validation ───────────────────────────────────────

    def test_access_context_missing_category_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """access_context without category → 400."""
        body = {"data": {"api": {"uri": "/api/v1/test", "verb": "GET"},
                         "access_context": {"action": "project.metadata.view", "role": "owner"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "category" in resp.json()["message"]

    def test_access_context_missing_action_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """access_context without action → 400."""
        body = {"data": {"api": {"uri": "/api/v1/test", "verb": "GET"},
                         "access_context": {"category": "project", "role": "owner"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "action" in resp.json()["message"]

    def test_access_context_missing_role_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """access_context without role → 400."""
        body = {"data": {"api": {"uri": "/api/v1/test", "verb": "GET"},
                         "access_context": {"category": "project", "action": "project.metadata.view"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "role" in resp.json()["message"]

    def test_access_context_non_object_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """access_context as a string (non-object) → 400."""
        body = {"data": {"api": {"uri": "/api/v1/test", "verb": "GET"}, "access_context": "project"}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "access_context" in resp.json()["message"]

    def test_access_context_category_too_long_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """access_context.category exceeding 100 chars → 400."""
        body = {"data": {"api": {"uri": "/api/v1/test", "verb": "GET"},
                         "access_context": {"category": "x" * 101, "action": "view", "role": "owner"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "category" in resp.json()["message"]

    def test_access_context_action_too_long_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """access_context.action exceeding 100 chars → 400."""
        body = {"data": {"api": {"uri": "/api/v1/test", "verb": "GET"},
                         "access_context": {"category": "project", "action": "a" * 101, "role": "owner"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "action" in resp.json()["message"]

    def test_access_context_role_too_long_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """access_context.role exceeding 100 chars → 400."""
        body = {"data": {"api": {"uri": "/api/v1/test", "verb": "GET"},
                         "access_context": {"category": "project", "action": "view", "role": "r" * 101}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "role" in resp.json()["message"]

    def test_access_context_empty_string_field_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """access_context field with empty string → 400."""
        body = {"data": {"api": {"uri": "/api/v1/test", "verb": "GET"},
                         "access_context": {"category": "", "action": "view", "role": "owner"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "category" in resp.json()["message"]

    def test_access_context_omitted_passes_validation(self, client, valid_token, trace_headers, authed_decode):
        """Request without access_context passes (it is optional)."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {
                "decision": "allow", "reasons": [], "waivers_applied": [],
                "tenant_id": "tenant_a", "policy_version": "v1.0.0", "timestamp": 1000000000
            }
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/api/v1/test", "verb": "GET"}}},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200

    def test_access_context_valid_with_api_passes(self, client, valid_token, trace_headers, authed_decode):
        """Valid access_context with all three fields alongside api context → 200."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {
                "decision": "allow", "reasons": [], "waivers_applied": [],
                "tenant_id": "tenant_a", "policy_version": "v1.0.0", "timestamp": 1000000000
            }
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {
                    "api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                    "access_context": {
                        "category": "project",
                        "action": "project.metadata.view",
                        "role": "owner"
                    }
                }},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200

    # ── access_context.id (category == "workspaces") ───────────────────────

    def test_access_context_workspace_missing_workspace_id_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """category=='workspaces' without id → 400."""
        body = {"data": {"api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                         "access_context": {"category": "workspaces",
                                            "action": "workspace.settings.view",
                                            "roles": ["admin"]}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "data.access_context.id" in resp.json()["message"]

    def test_access_context_workspace_empty_workspace_id_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """category=='workspaces' with empty id → 400."""
        body = {"data": {"api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                         "access_context": {"category": "workspaces",
                                            "id": "",
                                            "action": "workspace.settings.view",
                                            "roles": ["admin"]}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "data.access_context.id" in resp.json()["message"]

    def test_access_context_workspace_id_too_long_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """category=='workspaces' with id > 100 chars → 400."""
        body = {"data": {"api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                         "access_context": {"category": "workspaces",
                                            "id": "w" * 101,
                                            "action": "workspace.settings.view",
                                            "roles": ["admin"]}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "data.access_context.id" in resp.json()["message"]
        assert "100" in resp.json()["message"]

    def test_access_context_workspace_missing_roles_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """category=='workspaces' without roles → 400."""
        body = {"data": {"api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                         "access_context": {"category": "workspaces",
                                            "id": "workspace_finance",
                                            "action": "workspace.settings.view"}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "roles" in resp.json()["message"]

    def test_access_context_workspace_empty_roles_list_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """category=='workspaces' with empty roles list → 400."""
        body = {"data": {"api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                         "access_context": {"category": "workspaces",
                                            "id": "workspace_finance",
                                            "action": "workspace.settings.view",
                                            "roles": []}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "roles" in resp.json()["message"]

    def test_access_context_workspace_non_string_role_item_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """category=='workspaces' with non-string role item → 400."""
        body = {"data": {"api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                         "access_context": {"category": "workspaces",
                                            "id": "workspace_finance",
                                            "action": "workspace.settings.view",
                                            "roles": [123]}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "roles" in resp.json()["message"]

    def test_access_context_workspace_empty_string_role_item_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """category=='workspaces' with empty string role item → 400."""
        body = {"data": {"api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                         "access_context": {"category": "workspaces",
                                            "id": "workspace_finance",
                                            "action": "workspace.settings.view",
                                            "roles": [""]}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "roles" in resp.json()["message"]

    def test_access_context_workspace_role_too_long_returns_400(self, client, valid_token, trace_headers, authed_decode):
        """category=='workspaces' with role exceeding 100 chars → 400."""
        body = {"data": {"api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                         "access_context": {"category": "workspaces",
                                            "id": "workspace_finance",
                                            "action": "workspace.settings.view",
                                            "roles": ["a" * 101]}}}
        resp = self._make_request(client, valid_token, trace_headers, authed_decode, body)
        assert resp.status_code == 400
        assert "roles" in resp.json()["message"]
        assert "100" in resp.json()["message"]

    def test_access_context_workspace_role_field_is_ignored(self, client, valid_token, trace_headers, authed_decode):
        """category=='workspaces' with an extra role field still passes if required fields are present."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {"decision": "allow", "reasons": [], "waivers_applied": [],
                                     "tenant_id": "tenant_a", "policy_version": "v1.0.0", "timestamp": 1000000000}
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {
                    "api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                    "access_context": {
                        "category": "workspaces",
                        "id": "workspace_finance",
                        "action": "workspace.settings.view",
                        "roles": ["admin"],
                        "role": "admin"
                    }
                }},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200

    def test_access_context_workspace_with_workspace_id_passes(self, client, valid_token, trace_headers, authed_decode):
        """category=='workspaces' with valid id → 200"""
        captured = {}
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode

            def _capture(jwt_payload, request_data, headers=None, audit_sink=None):
                captured["request_data"] = request_data
                return {"decision": "allow", "reasons": [], "waivers_applied": [],
                        "tenant_id": "tenant_a", "policy_version": "v1.0.0", "timestamp": 1000000000}

            mock_svc.side_effect = _capture
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {
                    "api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "DELETE"},
                    "access_context": {
                        "category": "workspaces",
                        "id": "workspace_finance",
                        "action": "workspace.projects.delete",
                        "roles": ["admin"]
                    }
                }},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200
        forwarded_ac = captured["request_data"]["data"]["access_context"]
        assert forwarded_ac["id"] == "workspace_finance"
        assert forwarded_ac["category"] == "workspaces"

    def test_access_context_non_workspaces_strips_workspace_id_from_payload(self, client, valid_token, trace_headers, authed_decode):
        """category != 'workspaces' with id present → 200 and id is stripped before forwarding."""
        captured = {}
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode

            def _capture(jwt_payload, request_data, headers=None, audit_sink=None):
                captured["request_data"] = request_data
                return {"decision": "allow", "reasons": [], "waivers_applied": [],
                        "tenant_id": "tenant_a", "policy_version": "v1.0.0", "timestamp": 1000000000}

            mock_svc.side_effect = _capture
            resp = client.post(
                "/v1/policies/decide",
                json={"data": {
                    "api": {"uri": "/api/v1/canvas/projects/prj-1234", "verb": "GET"},
                    "access_context": {
                        "category": "project",
                        "id": "workspace_finance",  # should be dropped
                        "action": "project.metadata.view",
                        "role": "owner"
                    }
                }},
                headers={**trace_headers, "Authorization": valid_token}
            )
        assert resp.status_code == 200
        forwarded_ac = captured["request_data"]["data"]["access_context"]
        assert "id" not in forwarded_ac
        assert forwarded_ac["category"] == "project"


class TestDocsEndpoints:
    """Test suite for /docs and /openapi.yaml endpoints."""

    @pytest.fixture
    def client(self, mock_external_dependencies):
        """Create test client.
        
        Uses mock_external_dependencies fixture to ensure config is mocked before
        importing app.main (which triggers module-level config reads).
        """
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
        # External init script is referenced (CSP compliance - no inline JS)
        assert "static/swagger-init.js" in response.text
        assert "swagger-static/swagger-ui.css" in response.text

    def test_swagger_init_js_is_served(self, client):
        """GET /static/swagger-init.js returns 200 with JavaScript content.
        
        Ensures the external init script referenced by /docs is actually served,
        preventing regressions where the HTML references a missing asset.
        """
        response = client.get("/static/swagger-init.js")

        assert response.status_code == 200
        assert "javascript" in response.headers["content-type"]
        assert "SwaggerUIBundle" in response.text

    def test_docs_contains_swagger_ui_bundle(self, client, tmp_path, monkeypatch):
        """GET /docs response includes the Swagger UI bundle script tag, external
        init script (for CSP compliance), and does not reference the standalone 
        preset or contain inline JavaScript."""
        spec_file = tmp_path / "api-spec.yaml"
        spec_file.write_text("openapi: 3.0.3\ninfo:\n  title: Test\n  version: 1.0.0\npaths: {}\n")

        import app.main as main_module
        monkeypatch.setattr(main_module, "_SPEC_PATH", spec_file)

        response = client.get("/docs")

        assert "swagger-static/swagger-ui-bundle.js" in response.text
        # External init script for CSP compliance (no inline scripts)
        assert "static/swagger-init.js" in response.text
        # The standalone preset script is not loaded, so it must not be referenced
        # in the JS config either — referencing it without the script causes a
        # runtime ReferenceError and breaks /docs in the browser.
        assert "swagger-ui-standalone-preset.js" not in response.text
        assert "SwaggerUIStandalonePreset" not in response.text
        # Ensure no inline script (CSP compliance) - should use external file
        assert "const ui = SwaggerUIBundle" not in response.text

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
