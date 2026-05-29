"""
Working tests for app/main.py using correct TestClient API
"""
import pytest
from unittest.mock import patch, MagicMock
import jwt as pyjwt
import time


class TestMainModuleWorking:
    """Test main module with correct API."""
    
    def test_app_instance(self):
        """Test FastAPI app instance exists."""
        from app.main import app
        assert app is not None
        assert hasattr(app, 'title')
    
    def test_get_public_key_for_realm_function(self):
        """Test get_public_key_for_realm function."""
        with patch('requests.get') as mock_get:
            mock_response = MagicMock()
            mock_response.json.return_value = {"public_key": "MOCK_PUBLIC_KEY_DATA"}
            mock_response.raise_for_status = MagicMock()
            mock_get.return_value = mock_response
            
            from data.keycloakAdapter import fetch_realm_public_key
            result = fetch_realm_public_key('tenant_a')
            
            assert "MOCK_PUBLIC_KEY_DATA" in result
            assert "BEGIN PUBLIC KEY" in result


class TestMainAPIWorking:
    """Test main API endpoints with working client."""
    
    @pytest.fixture
    def client(self):
        """Create working test client."""
        from fastapi.testclient import TestClient
        from app.main import app
        # Use FastAPI's TestClient which is compatible
        client = TestClient(app)
        return client
    
    def test_health_endpoint_exists(self, client):
        """Test health endpoint is accessible."""
        with patch('service.authorizationService.health_check_service') as mock_health:
            mock_health.return_value = {
                "status": "healthy",
                "timestamp": int(time.time_ns()),
                "dependencies": {}
            }
            
            response = client.get("/v1/policies/health")
            assert response.status_code == 200
    
    def test_decide_endpoint_requires_auth(self, client, trace_headers):
        """Test decide endpoint requires authentication."""
        response = client.post(
            "/v1/policies/decide",
            json={"data": {"api": {"uri": "/test", "verb": "GET"}}},
            headers=trace_headers
        )
        # Should fail with 403 due to missing authorization or 400 for missing trace headers
        assert response.status_code in [403, 400]
    
    def test_decide_with_valid_request(self, client, trace_headers):
        """Test decide endpoint with valid authenticated request."""
        with patch('jwt.decode') as mock_decode, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_eval:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/tenant_a",
                "sub": "user123",
                "preferred_username": "user"
            }
            
            mock_eval.return_value = {
                "decision": "allow",
                "reasons": [],
                "tenant_id": "test",
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns())
            }
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/api/test", "verb": "GET"}}},
                headers={**trace_headers, "Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 200
            assert response.json()["result"]["decision"] == "allow"
    
    def test_decide_missing_api_data(self, client, trace_headers):
        """Test decide with missing API data."""
        with patch('jwt.decode') as mock_decode, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {"sub": "user123", "iss": "https://test.com/realms/tenant_a"}
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {}},
                headers={**trace_headers, "Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 400
    
    def test_decide_invalid_verb(self, client, trace_headers):
        """Test decide with invalid HTTP verb."""
        with patch('jwt.decode') as mock_decode, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {"sub": "user123", "iss": "https://test.com/realms/tenant_a"}
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "INVALID"}}},
                headers={**trace_headers, "Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 400
    
    def test_decide_expired_token(self, client, trace_headers):
        """Test decide with expired token."""
        with patch('jwt.decode') as mock_decode, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.side_effect = pyjwt.ExpiredSignatureError("Expired")
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "GET"}}},
                headers={**trace_headers, "Authorization": "Bearer expired.token"}
            )
            
            assert response.status_code == 401
    
    def test_decide_invalid_algorithm(self, client, trace_headers):
        """Test decide with unsupported algorithm."""
        with patch('jwt.decode') as mock_decode, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "HS256"}
            mock_decode.side_effect = pyjwt.InvalidAlgorithmError("Not supported")
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "GET"}}},
                headers={**trace_headers, "Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 401
    
    def test_decide_generic_exception(self, client, trace_headers):
        """Test decide with generic exception."""
        with patch('jwt.decode') as mock_decode, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.side_effect = Exception("Unknown error")
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "GET"}}},
                headers={**trace_headers, "Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 401
    
    def test_decide_denial_returns_403(self, client, trace_headers):
        """Test decide returns 403 on denial."""
        with patch('jwt.decode') as mock_decode, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_eval:
            
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {"sub": "user123", "preferred_username": "user", "iss": "https://test.com/realms/tenant_a"}
            
            mock_eval.return_value = {
                "decision": "deny",
                "reasons": [{"code": "DENIED"}],
                "tenant_id": "test",
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns())
            }
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "DELETE"}}},
                headers={**trace_headers, "Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 403

    def test_decide_with_metadata_forwards_validated_payload(self, client, trace_headers):
        """Validated metadata should be passed into the authorization service request."""
        with patch('jwt.decode') as mock_decode, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_eval:

            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/tenant_a",
                "sub": "user123",
                "preferred_username": "user"
            }

            mock_eval.return_value = {
                "decision": "allow",
                "reasons": [],
                "tenant_id": "test",
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns())
            }

            payload = {
                "data": {
                    "api": {"uri": "/api/test", "verb": "POST"},
                    "metadata": {
                        "customer": {"userId": "user-789"},
                        "orderDate": "2025-03-15T00:00:00Z",
                        "amount": 99.99
                    }
                }
            }

            response = client.post(
                "/v1/policies/decide",
                json=payload,
                headers={**trace_headers, "Authorization": "Bearer test.token"}
            )

            assert response.status_code == 200
            forwarded_request = mock_eval.call_args.args[1]
            assert forwarded_request["data"]["metadata"] == payload["data"]["metadata"]

    def test_decide_rejects_invalid_metadata(self, client, trace_headers):
        """Malformed metadata should be rejected before service evaluation."""
        with patch('jwt.decode') as mock_decode, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_eval:

            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/tenant_a",
                "sub": "user123",
                "preferred_username": "user"
            }

            response = client.post(
                "/v1/policies/decide",
                json={
                    "data": {
                        "api": {"uri": "/api/test", "verb": "POST"},
                        "metadata": {"flag": True}
                    }
                },
                headers={**trace_headers, "Authorization": "Bearer test.token"}
            )

            assert response.status_code == 400
            assert "Metadata validation failed" in response.json()["message"]
            mock_eval.assert_not_called()
