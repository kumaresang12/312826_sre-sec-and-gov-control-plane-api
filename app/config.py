"""
Application configuration using environment variables with defaults.
This eliminates the need for external config.json files.
"""
import os
import json
import logging
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

# Configuration dictionary with defaults
CONFIG = {
    "logLevel": os.getenv("LOG_LEVEL", "INFO"),
    "keycloak": {
        "url": os.getenv("KEYCLOAK_URL", "https://reinventionai-sandbox.accenture.com/keycloak"),
        "realm": os.getenv("KEYCLOAK_REALM", "riai-poc")  # Fallback realm (optional)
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
        "roles": "resource_access.{{azp}}.roles",  # Dynamic client-based role extraction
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
            "api": {
                "uri": "{{request.data.api.uri}}",
                "action": "{{request.data.api.verb}}"
            },
            "graphql": {
                "type": "{{request.data.graphql.type}}",
                "operation": "{{request.data.graphql.operation}}"
            },
            "classification_context": "{{request.data.classification_context}}",
            "resource": "{{request.data.resource}}",
            "trace_context": {
                "trace_id": "{{headers.x-trace-id}}",
                "run_id": "{{headers.x-run-id}}"
            },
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


def extract_dynamic_roles(jwt_payload: Dict[str, Any]) -> List[str]:
    """
    Extract roles from JWT based on the azp (authorized party) claim.
    Falls back to realm roles if client-specific roles are not found.
    
    This allows the application to work with any Keycloak client (temporal, marketplace, etc.)
    without hardcoding the client name.
    
    Args:
        jwt_payload: The decoded JWT payload
        
    Returns:
        List of role strings
    """
    # Try azp-based client roles first
    if 'azp' in jwt_payload:
        client_name = jwt_payload['azp']
        client_roles = jwt_payload.get('resource_access', {}).get(client_name, {}).get('roles', [])
        if client_roles:
            logger.debug(f"Extracted {len(client_roles)} roles from client '{client_name}'")
            return client_roles
    
    # Fallback to realm roles
    realm_roles = jwt_payload.get('realm_access', {}).get('roles', [])
    if realm_roles:
        logger.debug(f"Extracted {len(realm_roles)} realm roles as fallback")
        return realm_roles
    
    logger.warning("No roles found in JWT payload")
    return []


def extract_realm_from_issuer(issuer_url: str) -> str:
    """
    Extract realm name from Keycloak issuer URL.
    
    Example: "https://keycloak.com/realms/my-realm" -> "my-realm"
    
    Args:
        issuer_url: The issuer URL from JWT token
        
    Returns:
        Extracted realm name or "unknown" if extraction fails
    """
    try:
        if '/realms/' in issuer_url:
            return issuer_url.split('/realms/')[-1].strip('/')
        return "unknown"
    except Exception as e:
        logger.warning(f"Failed to extract realm from issuer {issuer_url}: {str(e)}")
        return "unknown"


def validate_issuer(issuer_url: str) -> bool:
    """
    Validate that the JWT issuer URL comes from the configured Keycloak instance.
    This allows any realm from the trusted Keycloak instance without maintaining a whitelist.
    
    Args:
        issuer_url: The issuer URL from JWT token (e.g., "https://keycloak.com/realms/tenant_a")
        
    Returns:
        True if issuer is from the configured Keycloak instance, False otherwise
    """
    config = get_config()
    keycloak_url = config.get('keycloak', {}).get('url', '')
    
    if not keycloak_url or not issuer_url:
        return False
    
    # Normalize URLs (remove trailing slashes)
    keycloak_base = keycloak_url.rstrip('/')
    issuer_base = issuer_url.rstrip('/')
    
    # Check if issuer starts with the configured Keycloak URL
    # This ensures tokens only come from our trusted Keycloak instance
    return issuer_base.startswith(keycloak_base)
