"""
Tests for app.config module.
"""
import os
import pytest
from unittest.mock import patch


class TestConfig:
    """Test suite for configuration module."""
    
    def test_get_config_defaults(self):
        """Test getting default configuration values."""
        from config.config import get_config
        
        config = get_config()
        
        assert config is not None
        assert 'logLevel' in config
        assert 'keycloak' in config
        assert 'opa' in config
        assert 'cors' in config
        assert 'apiFeatures' in config
    
    def test_get_config_keycloak(self):
        """Test Keycloak configuration."""
        from config.config import get_config
        
        config = get_config()
        
        assert 'url' in config['keycloak']
        assert 'realm' in config['keycloak']
        assert isinstance(config['keycloak']['url'], str)
        assert isinstance(config['keycloak']['realm'], str)
    
    def test_get_config_opa(self):
        """Test OPA configuration."""
        from config.config import get_config
        
        config = get_config()
        
        assert 'url' in config['opa']
        assert 'authzPolicy' in config['opa']
        assert 'policyVersion' in config['opa']
    
    def test_get_config_cors(self):
        """Test CORS configuration."""
        from config.config import get_config
        
        config = get_config()
        
        assert 'origins' in config['cors']
        assert isinstance(config['cors']['origins'], list)
    
    def test_get_config_api_features(self):
        """Test API features configuration."""
        from config.config import get_config
        
        config = get_config()
        
        assert 'enableSecurityHeaders' in config['apiFeatures']
        assert isinstance(config['apiFeatures']['enableSecurityHeaders'], bool)
        assert 'securityHeaders' in config['apiFeatures']
        assert 'defaultHeaders' in config['apiFeatures']['securityHeaders']
    
    def test_get_config_security_headers(self):
        """Test security headers configuration."""
        from config.config import get_config
        
        config = get_config()
        headers = config['apiFeatures']['securityHeaders']['defaultHeaders']
        
        assert 'Cache-Control' in headers
        assert 'Content-Security-Policy' in headers
        assert 'Strict-Transport-Security' in headers
        assert 'X-Content-Type-Options' in headers
        assert 'X-Frame-Options' in headers
        assert 'X-XSS-Protection' in headers
    
    def test_get_config_with_env_vars(self):
        """Test configuration with environment variables."""
        with patch.dict(os.environ, {
            'LOG_LEVEL': 'DEBUG',
            'KEYCLOAK_URL': 'https://custom.keycloak.com',
            'KEYCLOAK_REALM': 'custom-realm',
            'OPA_URL': 'http://custom-opa:8181'
        }):
            # Reload the module to pick up env vars
            import importlib
            import config.config as cfg_mod
            importlib.reload(cfg_mod)
            
            config = cfg_mod.get_config()
            
            assert config['logLevel'] == 'DEBUG'
            assert config['keycloak']['url'] == 'https://custom.keycloak.com'
            assert config['keycloak']['realm'] == 'custom-realm'
            assert config['opa']['url'] == 'http://custom-opa:8181'
    
    def test_get_jwt_mapper(self):
        """Test getting JWT mapper configuration."""
        from config.config import get_jwt_mapper
        
        mapper = get_jwt_mapper()
        
        assert mapper is not None
        assert 'claimMappings' in mapper
        assert 'requiredClaims' in mapper
        assert 'defaultValues' in mapper
        assert 'opaRequestMapping' in mapper
    
    def test_get_jwt_mapper_claim_mappings(self):
        """Test JWT mapper claim mappings."""
        from config.config import get_jwt_mapper
        
        mapper = get_jwt_mapper()
        mappings = mapper['claimMappings']
        
        assert 'tenant_id' in mappings
        assert 'roles' in mappings
        assert 'azp' in mappings
        assert 'aud' in mappings
        assert 'region' in mappings
    
    def test_get_jwt_mapper_required_claims(self):
        """Test JWT mapper required claims."""
        from config.config import get_jwt_mapper
        
        mapper = get_jwt_mapper()
        required = mapper['requiredClaims']
        
        assert isinstance(required, list)
        assert 'roles' in required
        assert 'azp' in required
        assert 'iss' in required
        # 'region' is no longer required — it is provided via data.region in the
        # request body for agent/connector/tool access, and optionally via JWT
        # claim for API/GraphQL requests using hardcoded Keycloak client mappers.
        assert 'region' not in required
        # Note: 'aud' is optional, not in requiredClaims
    
    def test_get_jwt_mapper_default_values(self):
        """Test JWT mapper default values."""
        from config.config import get_jwt_mapper
        
        mapper = get_jwt_mapper()
        defaults = mapper['defaultValues']
        
        assert 'tenant_id' in defaults
        assert defaults['tenant_id'] == 'unknown'
    
    def test_get_jwt_mapper_opa_request_mapping(self):
        """Test JWT mapper OPA request mapping."""
        from config.config import get_jwt_mapper
        
        mapper = get_jwt_mapper()
        opa_mapping = mapper['opaRequestMapping']
        
        assert 'input' in opa_mapping
        assert 'tenant_id' in opa_mapping['input']
        assert 'identity' in opa_mapping['input']
        assert 'api' in opa_mapping['input']
        assert 'agent' in opa_mapping['input']
        assert 'connector' in opa_mapping['input']
        assert 'tool' in opa_mapping['input']
    
    def test_extract_dynamic_roles_from_azp_client(self):
        """Test extracting roles from azp-based client."""
        from service.authorizationService import extract_dynamic_roles
        
        jwt_payload = {
            "azp": "decision-api",
            "resource_access": {
                "decision-api": {
                    "roles": ["admin", "user"]
                }
            },
            "realm_access": {
                "roles": ["realm-user"]
            }
        }
        
        roles = extract_dynamic_roles(jwt_payload)
        
        assert roles == ["admin", "user"]
    
    def test_extract_dynamic_roles_fallback_to_realm(self):
        """Test fallback to realm roles when client roles not found."""
        from service.authorizationService import extract_dynamic_roles
        
        jwt_payload = {
            "azp": "decision-api",
            "resource_access": {},
            "realm_access": {
                "roles": ["realm-admin", "realm-user"]
            }
        }
        
        roles = extract_dynamic_roles(jwt_payload)
        
        assert roles == ["realm-admin", "realm-user"]
    
    def test_extract_dynamic_roles_no_azp(self):
        """Test extracting roles when azp is missing."""
        from service.authorizationService import extract_dynamic_roles
        
        jwt_payload = {
            "realm_access": {
                "roles": ["realm-user"]
            }
        }
        
        roles = extract_dynamic_roles(jwt_payload)
        
        assert roles == ["realm-user"]
    
    def test_extract_dynamic_roles_no_roles(self):
        """Test extracting roles when no roles are present."""
        from service.authorizationService import extract_dynamic_roles
        
        jwt_payload = {
            "azp": "decision-api"
        }
        
        roles = extract_dynamic_roles(jwt_payload)
        
        assert roles == []
    
    def test_aud_is_optional(self):
        """Test that aud is not in required claims (optional)."""
        from config.config import get_jwt_mapper
        
        mapper = get_jwt_mapper()
        required = mapper['requiredClaims']
        
        # aud should NOT be in required claims
        assert 'aud' not in required
    
    def test_validate_issuer_from_trusted_keycloak(self):
        """Test validate_issuer with issuer from configured Keycloak instance."""
        import os
        from service.authorizationService import validate_issuer
        
        with patch('service.authorizationService.get_config') as mock_config:
            mock_config.return_value = {
                'keycloak': {'url': 'https://reinventionai-sandbox.accenture.com/keycloak'}
            }
            
            # Issuer from the configured Keycloak instance (any realm)
            issuer = "https://reinventionai-sandbox.accenture.com/keycloak/realms/new-tenant"
            result = validate_issuer(issuer)
            
            assert result is True
    
    def test_validate_issuer_different_realm_same_keycloak(self):
        """Test validate_issuer accepts any realm from same Keycloak instance."""
        import os
        from service.authorizationService import validate_issuer
        
        with patch('service.authorizationService.get_config') as mock_config:
            mock_config.return_value = {
                'keycloak': {'url': 'https://reinventionai-sandbox.accenture.com/keycloak'}
            }
            
            # Different realm, but same Keycloak base URL
            issuer = "https://reinventionai-sandbox.accenture.com/keycloak/realms/completely-new-realm"
            result = validate_issuer(issuer)
            
            assert result is True
    
    def test_validate_issuer_untrusted_keycloak(self):
        """Test validate_issuer rejects issuer from different Keycloak instance."""
        import os
        from service.authorizationService import validate_issuer
        
        with patch('service.authorizationService.get_config') as mock_config:
            mock_config.return_value = {
                'keycloak': {'url': 'https://reinventionai-sandbox.accenture.com/keycloak'}
            }
            
            # Different Keycloak instance
            issuer = "https://malicious-keycloak.com/realms/tenant_a"
            result = validate_issuer(issuer)
            
            assert result is False
    
    def test_validate_issuer_with_trailing_slashes(self):
        """Test validate_issuer handles trailing slashes correctly."""
        import os
        from service.authorizationService import validate_issuer
        
        with patch('service.authorizationService.get_config') as mock_config:
            mock_config.return_value = {
                'keycloak': {'url': 'https://reinventionai-sandbox.accenture.com/keycloak/'}
            }
            
            issuer = "https://reinventionai-sandbox.accenture.com/keycloak/realms/tenant_b/"
            result = validate_issuer(issuer)
            
            assert result is True
    
    def test_extract_realm_from_issuer_success(self):
        """Test extracting realm from valid issuer URL."""
        from service.authorizationService import extract_realm_from_issuer
        
        issuer = "https://keycloak.com/realms/tenant_a"
        result = extract_realm_from_issuer(issuer)
        
        assert result == "tenant_a"
    
    def test_extract_realm_from_issuer_with_trailing_slash(self):
        """Test extracting realm with trailing slash."""
        from service.authorizationService import extract_realm_from_issuer
        
        issuer = "https://keycloak.com/realms/tenant_b/"
        result = extract_realm_from_issuer(issuer)
        
        assert result == "tenant_b"
    
    def test_extract_realm_from_issuer_no_realms(self):
        """Test extracting realm from URL without /realms/ path."""
        from service.authorizationService import extract_realm_from_issuer
        
        issuer = "https://keycloak.com"
        result = extract_realm_from_issuer(issuer)
        
        assert result == "unknown"
