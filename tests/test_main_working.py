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
    
    def test_get_public_key_function(self):
        """Test get_public_key function."""
        with patch('requests.get') as mock_get:
            mock_resp = MagicMock()
            mock_resp.json.return_value = {"public_key": "TEST_KEY"}
            mock_get.return_value = mock_resp
            
            from app.main import get_public_key
            result = get_public_key()
            
            assert "TEST_KEY" in result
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
    
    def test_decide_endpoint_requires_auth(self, client):
        """Test decide endpoint requires authentication."""
        response = client.post(
            "/v1/policies/decide",
            json={"data": {"api": {"uri": "/test", "verb": "GET"}}}
        )
        # Should fail with 403 due to missing authorization
        assert response.status_code == 403
    
    def test_decide_with_valid_request(self, client):
        """Test decide endpoint with valid authenticated request."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_eval:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/test",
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
                headers={"Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 200
            assert response.json()["decision"] == "allow"
    
    def test_decide_missing_api_data(self, client):
        """Test decide with missing API data."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {"sub": "user123"}
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {}},
                headers={"Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 400
    
    def test_decide_invalid_verb(self, client):
        """Test decide with invalid HTTP verb."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {"sub": "user123"}
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "INVALID"}}},
                headers={"Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 400
    
    def test_decide_expired_token(self, client):
        """Test decide with expired token."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.side_effect = pyjwt.ExpiredSignatureError("Expired")
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "GET"}}},
                headers={"Authorization": "Bearer expired.token"}
            )
            
            assert response.status_code == 401
    
    def test_decide_invalid_algorithm(self, client):
        """Test decide with unsupported algorithm."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "HS256"}
            mock_decode.side_effect = pyjwt.InvalidAlgorithmError("Not supported")
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "GET"}}},
                headers={"Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 401
    
    def test_decide_generic_exception(self, client):
        """Test decide with generic exception."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.side_effect = Exception("Unknown error")
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "GET"}}},
                headers={"Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 401
    
    def test_decide_denial_returns_403(self, client):
        """Test decide returns 403 on denial."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_eval:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {"sub": "user123", "preferred_username": "user"}
            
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
                headers={"Authorization": "Bearer test.token"}
            )
            
            assert response.status_code == 403
