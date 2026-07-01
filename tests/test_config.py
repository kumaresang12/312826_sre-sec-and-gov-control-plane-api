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

    def test_extract_dynamic_roles_obo_flow(self):
        """Test OBO flow: roles extracted from resource_access[aud] when aud != azp."""
        from service.authorizationService import extract_dynamic_roles

        jwt_payload = {
            "azp": "canvas-backend-core",
            "aud": "integration-hub-backend-core",
            "resource_access": {
                "integration-hub-backend-core": {
                    "roles": ["manager"]
                }
            }
        }

        roles = extract_dynamic_roles(jwt_payload)

        assert roles == ["manager"]

    def test_extract_dynamic_roles_obo_flow_aud_as_list(self):
        """Test that list aud is NOT treated as OBO — falls back to azp roles.
        
        Normal client_credentials tokens have aud as a list of service audiences
        whose resource_access roles are unrelated service-level permissions.
        Only a single-string aud triggers the OBO branch.
        """
        from service.authorizationService import extract_dynamic_roles

        jwt_payload = {
            "azp": "canvas-backend-core",
            "aud": ["integration-hub-backend-core", "account"],
            "resource_access": {
                "canvas-backend-core": {
                    "roles": ["canvas-role-a"]
                },
                "integration-hub-backend-core": {
                    "roles": ["manager", "viewer"]
                }
            }
        }

        # List aud skips OBO branch — falls back to azp roles
        roles = extract_dynamic_roles(jwt_payload)

        assert roles == ["canvas-role-a"]

    def test_extract_dynamic_roles_aud_equals_azp(self):
        """Test normal flow: aud == azp, roles extracted from resource_access[azp]."""
        from service.authorizationService import extract_dynamic_roles

        jwt_payload = {
            "azp": "canvas-backend-core",
            "aud": "canvas-backend-core",
            "resource_access": {
                "canvas-backend-core": {
                    "roles": ["canvas-role-a", "canvas-role-b"]
                }
            }
        }

        roles = extract_dynamic_roles(jwt_payload)

        assert roles == ["canvas-role-a", "canvas-role-b"]

    def test_extract_dynamic_roles_obo_flow_no_aud_roles_falls_back_to_azp(self):
        """Test OBO flow where aud has no roles — falls back to azp roles."""
        from service.authorizationService import extract_dynamic_roles

        jwt_payload = {
            "azp": "canvas-backend-core",
            "aud": "some-other-service",
            "resource_access": {
                "canvas-backend-core": {
                    "roles": ["canvas-role-a"]
                }
            }
        }

        roles = extract_dynamic_roles(jwt_payload)

        assert roles == ["canvas-role-a"]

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


# ---------------------------------------------------------------------------
# TestPostgresConfig — tests for the postgres configuration section in app.config
# ---------------------------------------------------------------------------

class TestPostgresConfig:
    """Tests for the postgres configuration block in app.config."""

    _POSTGRES_ENV_KEYS = (
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DSN",
        "POSTGRES_POOL_MIN",
        "POSTGRES_POOL_MAX",
        "POSTGRES_SCHEMA",
    )

    def _clear_postgres_env(self):
        """Remove all known POSTGRES_* variables from the environment."""
        for key in self._POSTGRES_ENV_KEYS:
            os.environ.pop(key, None)

    def _load_real_config(self):
        """Reload app.config so CONFIG is re-evaluated from current env vars.

        The session-scoped patch on ``app.config.get_config`` (applied in
        conftest.py) is re-applied to the reloaded module so that other tests
        continue to see the mock rather than the real implementation.
        """
        import importlib
        import config.config as cfg_mod
        import app.config as app_conf_mod

        # Preserve any existing patched get_config before reload.
        original_get_config = getattr(app_conf_mod, "get_config", None)

        # Reload config.config so module-level CONFIG is reconstructed from
        # the current environment variables, then reload app.config so it
        # re-exports the updated values.
        importlib.reload(cfg_mod)
        app_config = importlib.reload(app_conf_mod)

        # Re-apply the preserved function (may be a mock) after the reload.
        if original_get_config is not None:
            app_config.get_config = original_get_config
        return app_config.CONFIG

    # --- Structure ---

    def test_should_include_postgres_key_in_config(self):
        """Happy path: CONFIG includes the 'postgres' top-level key."""
        config = self._load_real_config()

        assert 'postgres' in config

    def test_should_have_all_required_postgres_sub_keys(self):
        """All required postgres connection keys are present in the config block."""
        config = self._load_real_config()
        pg = config['postgres']

        for key in ('dsn', 'host', 'port', 'database', 'user', 'password',
                    'pool_min_size', 'pool_max_size', 'schema'):
            assert key in pg, f"Missing postgres config key: {key}"

    # --- Defaults (no env vars set) ---

    def test_should_default_host_to_none(self):
        """Default host is None when POSTGRES_HOST env var is absent."""
        with patch.dict(os.environ, {}, clear=False):
            self._clear_postgres_env()
            pg = self._load_real_config()['postgres']

        assert pg['host'] is None

    def test_should_default_port_to_none(self):
        """Default port is None when POSTGRES_PORT is absent."""
        with patch.dict(os.environ, {}, clear=False):
            self._clear_postgres_env()
            pg = self._load_real_config()['postgres']

        assert pg['port'] is None

    def test_should_default_database_to_none(self):
        """Default database name is None when POSTGRES_DB is absent."""
        with patch.dict(os.environ, {}, clear=False):
            self._clear_postgres_env()
            pg = self._load_real_config()['postgres']

        assert pg['database'] is None

    def test_should_default_user_to_none(self):
        """Default user is None when POSTGRES_USER is absent."""
        with patch.dict(os.environ, {}, clear=False):
            self._clear_postgres_env()
            pg = self._load_real_config()['postgres']

        assert pg['user'] is None

    def test_should_default_password_to_none(self):
        """Default password is None when POSTGRES_PASSWORD is absent."""
        with patch.dict(os.environ, {}, clear=False):
            self._clear_postgres_env()
            pg = self._load_real_config()['postgres']

        assert pg['password'] is None

    def test_should_default_pool_min_to_none(self):
        """Default pool_min_size is None when POSTGRES_POOL_MIN is absent."""
        with patch.dict(os.environ, {}, clear=False):
            self._clear_postgres_env()
            pg = self._load_real_config()['postgres']

        assert pg['pool_min_size'] is None

    def test_should_default_pool_max_to_none(self):
        """Default pool_max_size is None when POSTGRES_POOL_MAX is absent."""
        with patch.dict(os.environ, {}, clear=False):
            self._clear_postgres_env()
            pg = self._load_real_config()['postgres']

        assert pg['pool_max_size'] is None

    def test_should_default_dsn_to_none(self):
        """
        DSN defaults to None so individual params are used by default.
        Callers must set POSTGRES_DSN explicitly to override all other params.
        """
        with patch.dict(os.environ, {}, clear=False):
            self._clear_postgres_env()
            pg = self._load_real_config()['postgres']

        assert pg['dsn'] is None

    # --- Environment variable overrides ---

    def test_should_read_postgres_dsn_from_environment(self):
        """POSTGRES_DSN env var is forwarded as the 'dsn' config value."""
        dsn = 'postgresql://user:pw@host:5432/db'
        with patch.dict(os.environ, {'POSTGRES_DSN': dsn}):
            pg = self._load_real_config()['postgres']

        assert pg['dsn'] == dsn

    def test_should_read_postgres_host_from_environment(self):
        """POSTGRES_HOST env var overrides the default 'localhost'."""
        with patch.dict(os.environ, {'POSTGRES_HOST': 'custom-db-host'}):
            pg = self._load_real_config()['postgres']

        assert pg['host'] == 'custom-db-host'

    def test_should_read_postgres_port_from_environment(self):
        """POSTGRES_PORT env var is stored as a string (conversion is the caller's job)."""
        with patch.dict(os.environ, {'POSTGRES_PORT': '5433'}):
            pg = self._load_real_config()['postgres']

        assert pg['port'] == '5433'

    def test_should_read_postgres_database_from_environment(self):
        """POSTGRES_DB env var overrides the default database name."""
        with patch.dict(os.environ, {'POSTGRES_DB': 'evidence_db'}):
            pg = self._load_real_config()['postgres']

        assert pg['database'] == 'evidence_db'

    def test_should_read_pool_min_and_max_from_environment(self):
        """POSTGRES_POOL_MIN and POSTGRES_POOL_MAX are forwarded as strings."""
        with patch.dict(os.environ, {'POSTGRES_POOL_MIN': '5', 'POSTGRES_POOL_MAX': '20'}):
            pg = self._load_real_config()['postgres']

        assert pg['pool_min_size'] == '5'
        assert pg['pool_max_size'] == '20'
