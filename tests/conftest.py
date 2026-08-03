"""
Pytest configuration and shared fixtures.
"""
import os
import sys
import pytest
from unittest.mock import MagicMock, patch
from typing import Dict, Any


# Mock external dependencies BEFORE any imports of app.main
@pytest.fixture(scope='session', autouse=True)
def mock_external_dependencies():
    """Mock external dependencies at session level before any imports."""
    with patch('config.config.get_config') as mock_config, \
         patch('requests.get') as mock_get:
        
        # Mock get_config to return full test configuration
        mock_config.return_value = {
            'keycloak': {
                'url': 'https://keycloak.test.com',
                'realm': 'test-realm'
            },
            'opa': {
                'url': 'http://opa.test.com:8181',
                'authzPolicy': '/v1/data/authz/v1/decision/decision',
                'policyVersion': 'v1.0.0'
            },
            'postgres': {
                'dsn': None,
                'host': 'localhost',
                'port': '5432',
                'database': 'audit_events',
                'user': 'postgres',
                'password': '',
                'pool_min_size': '2',
                'pool_max_size': '10',
                'schema': 'secgov_audit',
                'tables': {
                    'evidence_packs': 'evidence_packs',
                    'evidence_pack_items': 'evidence_pack_items',
                    'controls': 'controls',
                    'waivers': 'waivers',
                },
            },
            'cors': {
                'origins': ['http://localhost:3000']
            },
            'logLevel': 'INFO',
            'apiFeatures': {
                'enableSecurityHeaders': False,
                'securityHeaders': {
                    'defaultHeaders': {
                        'Cache-Control': 'no-cache, no-store',
                        'Content-Security-Policy': "default-src 'self'",
                        'Content-Type': 'application/json',
                        'Strict-Transport-Security': 'max-age=31536000; includeSubdomains; preload',
                        'X-Content-Type-Options': 'nosniff',
                        'X-Frame-Options': 'DENY',
                        'X-XSS-Protection': '1'
                    }
                }
            }
        }
        
        # Mock requests.get for Keycloak public key
        mock_response = MagicMock()
        mock_response.json.return_value = {"public_key": "MOCK_PUBLIC_KEY"}
        mock_get.return_value = mock_response
        
        yield


@pytest.fixture(autouse=True)
def reset_env_vars():
    """Reset environment variables before each test."""
    original_env = os.environ.copy()
    yield
    os.environ.clear()
    os.environ.update(original_env)


@pytest.fixture(autouse=True)
def mock_audit_publish():
    """Prevent actual Kafka publishing via audit middleware during tests."""
    with patch('middleware.auditLogging._publish_audit_event'):
        yield


@pytest.fixture
def sample_jwt_payload() -> Dict[str, Any]:
    """Sample JWT payload for testing with client-specific roles."""
    return {
        "iss": "https://reinventionai-sandbox.accenture.com/keycloak/realms/riai-poc",
        "sub": "12345678-1234-1234-1234-123456789012",
        "azp": "decision-api",
        "aud": "account",
        "exp": 1738607999,
        "iat": 1738604399,
        "preferred_username": "test.user@example.com",
        "region": "us-east-1",
        "resource_access": {
            "decision-api": {
                "roles": ["admin", "user"]
            }
        },
        "realm_access": {
            "roles": ["realm-admin"]
        }
    }


@pytest.fixture
def trace_headers() -> Dict[str, str]:
    """Trace context headers required by API."""
    return {
        "x-trace-id": "550e8400-e29b-41d4-a716-446655440000",
        "x-request-id": "7c9e6679-7425-40de-944b-e07fc1f90ae7"
    }


@pytest.fixture
def sample_authorization_request() -> Dict[str, Any]:
    """Sample authorization request for testing."""
    return {
        "data": {
            "api": {
                "uri": "/api/assets/123",
                "verb": "GET"
            },
            "resource": {
                "asset_id": "123",
                "classification": "confidential"
            },
            "classification_context": {
                "level": "high"
            }
        }
    }


@pytest.fixture
def sample_opa_response() -> Dict[str, Any]:
    """Sample OPA response for testing."""
    return {
        "decision": "allow",
        "reasons": [],
        "waivers_applied": [],
        "tenant_id": "tenant_a",
        "policy_version": "v1.0.0",
        "timestamp": 1738604399000000000
    }


@pytest.fixture
def mock_opa_adapter(sample_opa_response):
    """Mock OPA adapter."""
    with patch('data.opaAdapter.evaluate_policy') as mock:
        mock.return_value = sample_opa_response
        yield mock


@pytest.fixture
def mock_requests():
    """Mock requests library."""
    with patch('requests.get') as mock_get, \
         patch('requests.post') as mock_post:
        
        # Mock successful OPA health check
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"status": "ok"}
        )
        
        # Mock successful OPA policy evaluation
        mock_post.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "result": {
                    "decision": "allow",
                    "reasons": [],
                    "tenant_id": "tenant_a",
                    "policy_version": "v1.0.0"
                }
            }
        )
        
        yield {"get": mock_get, "post": mock_post}


@pytest.fixture
def mock_jwt_decode():
    """Mock JWT decode function."""
    with patch('jwt.decode') as mock:
        mock.return_value = {
            "iss": "https://reinventionai-sandbox.accenture.com/keycloak/realms/riai-poc",
            "sub": "12345678-1234-1234-1234-123456789012",
            "azp": "decision-api",
            "aud": "account",
            "exp": 1738607999,
            "iat": 1738604399,
            "preferred_username": "test.user@example.com",
            "region": "us-east-1",
            "realm_access": {
                "roles": ["admin", "user"]
            }
        }
        yield mock


@pytest.fixture
def mock_jwt_get_unverified_header():
    """Mock JWT get_unverified_header function."""
    with patch('jwt.get_unverified_header') as mock:
        mock.return_value = {"alg": "RS256"}
        yield mock
