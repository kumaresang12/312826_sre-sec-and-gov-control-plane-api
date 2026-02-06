"""
Tests for app.main module.
"""
import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient
import jwt as pyjwt


class TestMainModule:
    """Test suite for main module functions."""
    
    def test_get_public_key(self):
        """Test getting Keycloak public key."""
        with patch('requests.get') as mock_get:
            mock_response = MagicMock()
            mock_response.json.return_value = {"public_key": "TEST_KEY"}
            mock_get.return_value = mock_response
            
            from app.main import get_public_key
            result = get_public_key()
            
            assert "BEGIN PUBLIC KEY" in result
            assert "TEST_KEY" in result
            assert "END PUBLIC KEY" in result
    
    def test_setup_app(self):
        """Test app setup configuration."""
        with patch('app.config.get_config') as mock_config:
            mock_config.return_value = {
                'logLevel': 'DEBUG',
                'cors': {'origins': ['http://localhost:3000']},
                'apiFeatures': {'enableSecurityHeaders': False}
            }
            
            from app.main import setup_app
            config = setup_app()
            
            assert config is not None
            assert config['logLevel'] == 'DEBUG'
            assert 'cors' in config
    
    def test_setup_app_with_security_headers(self):
        """Test app setup with security headers enabled."""
        with patch('app.config.get_config') as mock_config:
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
        with patch('app.main.get_public_key') as mock_key, \
             patch('app.config.get_config') as mock_config:
            
            mock_key.return_value = "-----BEGIN PUBLIC KEY-----\nMOCK_KEY\n-----END PUBLIC KEY-----"
            mock_config.return_value = {
                'logLevel': 'INFO',
                'cors': {'origins': ['*']},
                'apiFeatures': {'enableSecurityHeaders': False},
                'keycloak': {'url': 'https://test.com', 'realm': 'test'},
                'opa': {'url': 'http://opa:8181', 'authzPolicy': '/v1/data/authz/decision'}
            }
            
            # Import after mocking
            from app.main import app
            return TestClient(app)
    
    @pytest.fixture
    def valid_token(self):
        """Generate a valid test token."""
        return "Bearer eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.test.signature"
    
    def test_evaluate_authorization_success(self, client, valid_token, sample_authorization_request):
        """Test successful authorization evaluation."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_service:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/test",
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
                headers={"Authorization": valid_token}
            )
            
            assert response.status_code == 200
            data = response.json()
            assert data["decision"] == "allow"
            assert data["tenant_id"] == "test"
    
    def test_evaluate_authorization_deny(self, client, valid_token, sample_authorization_request):
        """Test authorization denial."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_service:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/test",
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
                headers={"Authorization": valid_token}
            )
            
            assert response.status_code == 403
    
    def test_evaluate_authorization_missing_token(self, client, sample_authorization_request):
        """Test authorization without token."""
        response = client.post(
            "/v1/policies/decide",
            json=sample_authorization_request
        )
        
        assert response.status_code == 403
    
    def test_evaluate_authorization_invalid_token(self, client, sample_authorization_request):
        """Test authorization with invalid token."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.side_effect = pyjwt.InvalidTokenError("Invalid token")
            
            response = client.post(
                "/v1/policies/decide",
                json=sample_authorization_request,
                headers={"Authorization": "Bearer invalid.token.here"}
            )
            
            assert response.status_code == 401
    
    def test_evaluate_authorization_expired_token(self, client, sample_authorization_request):
        """Test authorization with expired token."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.side_effect = pyjwt.ExpiredSignatureError("Token expired")
            
            response = client.post(
                "/v1/policies/decide",
                json=sample_authorization_request,
                headers={"Authorization": "Bearer expired.token.here"}
            )
            
            assert response.status_code == 401
    
    def test_evaluate_authorization_missing_api_field(self, client, valid_token):
        """Test authorization with missing API field."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/test",
                "preferred_username": "test.user"
            }
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {}},
                headers={"Authorization": valid_token}
            )
            
            assert response.status_code == 400
    
    def test_evaluate_authorization_missing_uri_verb(self, client, valid_token):
        """Test authorization with missing URI and verb."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/test",
                "preferred_username": "test.user"
            }
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {}}},
                headers={"Authorization": valid_token}
            )
            
            assert response.status_code == 400
    
    def test_evaluate_authorization_invalid_verb(self, client, valid_token):
        """Test authorization with invalid HTTP verb."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header:
            
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = {
                "iss": "https://test.com/realms/test",
                "preferred_username": "test.user"
            }
            
            response = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/test", "verb": "INVALID"}}},
                headers={"Authorization": valid_token}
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

