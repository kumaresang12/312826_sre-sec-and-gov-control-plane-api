"""
Application configuration using environment variables with defaults.
This eliminates the need for external config.json files.
"""
import os
import json

# Configuration dictionary with defaults
CONFIG = {
    "logLevel": os.getenv("LOG_LEVEL", "INFO"),
    "keycloak": {
        "url": os.getenv("KEYCLOAK_URL", "https://reinventionai-sandbox.accenture.com/keycloak"),
        "realm": os.getenv("KEYCLOAK_REALM", "riai-poc")
    },
    "opa": {
        "url": os.getenv("OPA_URL", "http://opa.opa.svc.cluster.local:8181"),
        "authzPolicy": os.getenv("OPA_AUTHZ_POLICY", "/v1/data/authz/v1/decision/decision"),
        "policyVersion": os.getenv("OPA_POLICY_VERSION", "v1.0.0")
    },
    "cors": {
        "origins": json.loads(os.getenv("CORS_ORIGINS", '["http://localhost:3000", "http://127.0.0.1:3000"]'))
    },
    "apiFeatures": {
        "enableSecurityHeaders": os.getenv("ENABLE_SECURITY_HEADERS", "true").lower() == "true",
        "securityHeaders": {
            "defaultHeaders": {
                "Cache-Control": "no-cache, no-store",
                "Content-Security-Policy": "default-src 'self'",
                "Content-Type": "application/json",
                "Strict-Transport-Security": "max-age=31536000; includeSubdomains; preload",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "X-XSS-Protection": "1"
            }
        }
    }
}

# JWT Mapper configuration
JWT_MAPPER = {
    "claimMappings": {
        "tenant_id": "iss",
        "roles": "realm_access.roles",
        "azp": "azp",
        "aud": "aud",
        "sub": "sub",
        "iat": "iat",
        "exp": "exp",
        "iss": "iss",
        "preferred_username": "preferred_username",
        "region": "region"
    },
    "requiredClaims": [
        "roles",
        "azp",
        "aud",
        "iss",
        "region"
    ],
    "defaultValues": {
        "tenant_id": "unknown"
    },
    "opaRequestMapping": {
        "input": {
            "tenant_id": "{{tenant_id}}",
            "region": "{{region}}",
            "identity": {
                "user_id": "{{preferred_username}}",
                "roles": "{{roles}}"
            },
            "api": "{{request.data.api.uri}}",
            "action": "{{request.data.api.verb}}",
            "classification_context": "{{request.data.classification_context}}",
            "resource": "{{request.data.resource}}",
            "jwt": {
                "azp": "{{azp}}",
                "aud": "{{aud}}"
            }
        }
    }
}


def get_config():
    """
    Get application configuration.
    
    Returns:
        Dictionary containing all configuration settings
    """
    return CONFIG


def get_jwt_mapper():
    """
    Get JWT mapper configuration.
    
    Returns:
        Dictionary containing JWT mapper settings
    """
    return JWT_MAPPER
