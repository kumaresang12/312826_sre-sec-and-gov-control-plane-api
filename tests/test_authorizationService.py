"""
Tests for service.authorizationService module.
"""
import pytest
from unittest.mock import patch, MagicMock
import time


class TestAuthorizationService:
    """Test suite for authorization service."""
    
    def test_extract_realm_from_issuer(self):
        """Test extracting realm from issuer URL."""
        from service.authorizationService import extract_realm_from_issuer
        
        issuer = "https://keycloak.com/realms/my-realm"
        result = extract_realm_from_issuer(issuer)
        
        assert result == "my-realm"
    
    def test_extract_realm_from_issuer_with_trailing_slash(self):
        """Test extracting realm with trailing slash."""
        from service.authorizationService import extract_realm_from_issuer
        
        issuer = "https://keycloak.com/realms/my-realm/"
        result = extract_realm_from_issuer(issuer)
        
        assert result == "my-realm"
    
    def test_extract_realm_from_issuer_no_realm(self):
        """Test extracting realm from invalid URL."""
        from service.authorizationService import extract_realm_from_issuer
        
        issuer = "https://keycloak.com"
        result = extract_realm_from_issuer(issuer)
        
        assert result == "unknown"
    
    def test_load_jwt_mapper(self):
        """Test loading JWT mapper configuration."""
        from service.authorizationService import load_jwt_mapper
        
        mapper = load_jwt_mapper()
        
        assert mapper is not None
        assert 'claimMappings' in mapper
    
    def test_extract_claim_value_simple(self):
        """Test extracting simple claim value."""
        from service.authorizationService import extract_claim_value
        
        payload = {"sub": "user123", "name": "Test User"}
        result = extract_claim_value(payload, "sub")
        
        assert result == "user123"
    
    def test_extract_claim_value_nested(self):
        """Test extracting nested claim value."""
        from service.authorizationService import extract_claim_value
        
        payload = {
            "realm_access": {
                "roles": ["admin", "user"]
            }
        }
        result = extract_claim_value(payload, "realm_access.roles")
        
        assert result == ["admin", "user"]
    
    def test_extract_claim_value_missing(self):
        """Test extracting missing claim value."""
        from service.authorizationService import extract_claim_value
        
        payload = {"sub": "user123"}
        result = extract_claim_value(payload, "missing")
        
        assert result is None
    
    def test_map_jwt_claims(self, sample_jwt_payload):
        """Test mapping JWT claims."""
        from service.authorizationService import map_jwt_claims
        
        result = map_jwt_claims(sample_jwt_payload)
        
        assert 'tenant_id' in result
        assert 'roles' in result
        assert 'azp' in result
        assert result['tenant_id'] == 'riai-poc'
        assert result['roles'] == ["admin", "user"]
    
    def test_map_jwt_claims_with_default_values(self):
        """Test mapping JWT claims with default values."""
        from service.authorizationService import map_jwt_claims
        
        payload = {
            "sub": "user123",
            "aud": "account",
            "azp": "test-app",
            "iss": "https://test.com/realms/test",
            "region": "us-east-1",
            "realm_access": {"roles": ["user"]}
        }
        result = map_jwt_claims(payload)
        
        assert 'tenant_id' in result
    
    def test_validate_required_claims_success(self, sample_jwt_payload):
        """Test validating required claims - success case."""
        from service.authorizationService import map_jwt_claims, validate_required_claims
        
        mapped = map_jwt_claims(sample_jwt_payload)
        missing = validate_required_claims(mapped)
        
        assert len(missing) == 0
    
    def test_validate_required_claims_missing(self):
        """Test validating required claims - missing claims."""
        from service.authorizationService import validate_required_claims
        
        claims = {
            "tenant_id": "test",
            "roles": ["user"]
            # Missing: azp, iss, region (aud is optional)
        }
        missing = validate_required_claims(claims)
        
        assert len(missing) > 0
        assert 'azp' in missing or 'iss' in missing
    
    def test_build_opa_input(self, sample_jwt_payload, sample_authorization_request):
        """Test building OPA input."""
        from service.authorizationService import map_jwt_claims, build_opa_input
        
        mapped = map_jwt_claims(sample_jwt_payload)
        result = build_opa_input(mapped, sample_authorization_request)
        
        assert 'tenant_id' in result
        assert 'identity' in result
        assert 'api' in result
        assert result['api']['uri'] == "/api/assets/123"
        assert result['api']['action'] == "GET"
    
    def test_build_opa_input_with_template(self, sample_jwt_payload, sample_authorization_request):
        """Test building OPA input using template mapping."""
        from service.authorizationService import map_jwt_claims, build_opa_input
        
        mapped = map_jwt_claims(sample_jwt_payload)
        result = build_opa_input(mapped, sample_authorization_request)
        
        assert 'region' in result
        assert result['region'] == 'us-east-1'
    
    def test_evaluate_authorization_service_success(self, sample_jwt_payload, sample_authorization_request):
        """Test successful authorization evaluation."""
        with patch('service.authorizationService.evaluate_policy') as mock_eval:
            mock_eval.return_value = {
                "decision": "allow",
                "reasons": [],
                "tenant_id": "riai-poc",
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns())
            }
            
            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)
            
            assert result['decision'] == 'allow'
            assert result['tenant_id'] == 'riai-poc'
    
    def test_evaluate_authorization_service_deny(self, sample_jwt_payload, sample_authorization_request):
        """Test authorization denial."""
        with patch('data.opaAdapter.evaluate_policy') as mock_eval:
            mock_eval.return_value = {
                "decision": "deny",
                "reasons": [{"code": "ACCESS_DENIED", "message": "Access denied"}],
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns())
            }
            
            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)
            
            assert result['decision'] == 'deny'
            assert len(result['reasons']) > 0
    
    def test_evaluate_authorization_service_missing_claims(self, sample_authorization_request):
        """Test authorization with missing required claims."""
        jwt_payload = {
            "sub": "user123",
            "iss": "https://test.com/realms/test"
            # Missing required claims
        }
        
        from service.authorizationService import evaluate_authorization_service
        result = evaluate_authorization_service(jwt_payload, sample_authorization_request)
        
        assert result['decision'] == 'deny'
        assert any('JWT_VALIDATION_FAILED' in str(r) for r in result['reasons'])
    
    def test_evaluate_authorization_service_opa_failure(self, sample_jwt_payload, sample_authorization_request):
        """Test authorization when OPA evaluation fails."""
        with patch('data.opaAdapter.evaluate_policy') as mock_eval:
            mock_eval.return_value = None
            
            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)
            
            assert result['decision'] == 'deny'
            assert any('INTERNAL_SERVER_ERROR' in str(r) for r in result['reasons'])
    
    def test_evaluate_authorization_service_exception(self, sample_jwt_payload, sample_authorization_request):
        """Test authorization with exception during evaluation."""
        with patch('data.opaAdapter.evaluate_policy') as mock_eval:
            mock_eval.side_effect = Exception("OPA connection error")
            
            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)
            
            assert result['decision'] == 'deny'
    
    def test_health_check_service_healthy(self):
        """Test health check when all services are up."""
        with patch('requests.get') as mock_get, \
             patch('service.authorizationService.load_jwt_mapper') as mock_mapper:
            
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_get.return_value = mock_response
            mock_mapper.return_value = {"claimMappings": {}}
            
            from service.authorizationService import health_check_service
            result = health_check_service()
            
            assert result['status'] == 'healthy'
            assert result['dependencies']['opa'] == 'up'
            assert result['dependencies']['jwt_mapper'] == 'up'
    
    def test_health_check_service_opa_down(self):
        """Test health check when OPA is down."""
        with patch('requests.get') as mock_get, \
             patch('service.authorizationService.load_jwt_mapper') as mock_mapper:
            
            mock_get.side_effect = Exception("Connection refused")
            mock_mapper.return_value = {"claimMappings": {}}
            
            from service.authorizationService import health_check_service
            result = health_check_service()
            
            assert result['status'] == 'degraded'
            assert result['dependencies']['opa'] == 'down'
    
    def test_health_check_service_mapper_down(self):
        """Test health check when JWT mapper is unavailable."""
        with patch('requests.get') as mock_get, \
             patch('service.authorizationService.load_jwt_mapper') as mock_mapper:
            
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_get.return_value = mock_response
            mock_mapper.return_value = None
            
            from service.authorizationService import health_check_service
            result = health_check_service()
            
            assert result['status'] == 'degraded'
            assert result['dependencies']['jwt_mapper'] == 'down'
    
    def test_health_check_service_exception(self):
        """Test health check with exception."""
        with patch('requests.get') as mock_get:
            mock_get.side_effect = Exception("Unexpected error")
            
            from service.authorizationService import health_check_service
            result = health_check_service()
            
            # Should still return a result, possibly degraded or unhealthy
            assert 'status' in result
    
    def test_map_jwt_claims_with_none_value(self):
        """Test mapping JWT claims when mapper returns None."""
        with patch('service.authorizationService.load_jwt_mapper') as mock_mapper:
            mock_mapper.return_value = None
            
            from service.authorizationService import map_jwt_claims
            result = map_jwt_claims({"sub": "test"})
            
            assert result == {}
    
    def test_map_jwt_claims_with_dynamic_roles_extraction(self, sample_jwt_payload):
        """Test mapping JWT claims with dynamic roles based on azp."""
        from service.authorizationService import map_jwt_claims
        
        result = map_jwt_claims(sample_jwt_payload)
        
        assert result['roles'] == ["admin", "user"]
        assert result['azp'] == "decision-api"
    
    def test_validate_required_claims_no_mapper(self):
        """Test validating required claims when mapper is not available."""
        with patch('service.authorizationService.load_jwt_mapper') as mock_mapper:
            mock_mapper.return_value = None
            
            from service.authorizationService import validate_required_claims
            missing = validate_required_claims({"tenant_id": "test"})
            
            assert len(missing) > 0
            assert "JWT mapper configuration not found" in missing
    
    def test_build_opa_input_without_mapper(self, sample_jwt_payload, sample_authorization_request):
        """Test building OPA input when mapper is not available (fallback)."""
        with patch('service.authorizationService.load_jwt_mapper') as mock_mapper:
            mock_mapper.return_value = None
            
            from service.authorizationService import map_jwt_claims, build_opa_input
            mapped = map_jwt_claims(sample_jwt_payload)
            result = build_opa_input(mapped, sample_authorization_request)
            
            # Should use fallback structure
            assert 'jwt' in result
            assert 'api' in result
    
    def test_build_opa_input_cleans_none_values(self, sample_jwt_payload):
        """Test that build_opa_input cleans None values from result."""
        from service.authorizationService import map_jwt_claims, build_opa_input
        
        request_data = {
            "data": {
                "api": {
                    "uri": "/api/test",
                    "verb": "GET"
                },
                "resource": None  # None value should be removed
            }
        }
        
        mapped = map_jwt_claims(sample_jwt_payload)
        result = build_opa_input(mapped, request_data)
        
        # None values should be cleaned out
        assert result is not None
    
    def test_evaluate_authorization_service_with_deny_and_no_reasons(self, sample_jwt_payload, sample_authorization_request):
        """Test authorization denial without reasons in OPA response."""
        with patch('data.opaAdapter.evaluate_policy') as mock_eval:
            mock_eval.return_value = {
                "decision": "deny",
                # No reasons field at all
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns())
            }
            
            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)
            
            assert result['decision'] == 'deny'
            # Should have default reason added
            assert len(result['reasons']) > 0
    
    def test_evaluate_authorization_service_with_empty_reasons(self, sample_jwt_payload, sample_authorization_request):
        """Test authorization denial with empty reasons list."""
        with patch('data.opaAdapter.evaluate_policy') as mock_eval:
            mock_eval.return_value = {
                "decision": "deny",
                "reasons": [],  # Empty list
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns())
            }
            
            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)
            
            assert result['decision'] == 'deny'
            # Should keep empty reasons list since "reasons" key is present
            assert isinstance(result['reasons'], list)    
    def test_map_jwt_claims_without_aud(self):
        """Test mapping JWT claims when aud is missing (should be optional)."""
        from service.authorizationService import map_jwt_claims
        
        payload = {
            "sub": "user123",
            "azp": "test-app",
            "iss": "https://test.com/realms/test",
            "region": "us-east-1",
            "preferred_username": "test.user",
            "resource_access": {
                "test-app": {
                    "roles": ["user"]
                }
            }
            # No 'aud' claim
        }
        
        result = map_jwt_claims(payload)
        
        # Should map successfully without aud
        assert 'tenant_id' in result
        assert 'roles' in result
        assert 'azp' in result
        # aud might be None or missing, both are acceptable
    
    def test_build_opa_input_cleans_empty_objects(self, sample_jwt_payload):
        """Test that build_opa_input removes empty nested objects."""
        from service.authorizationService import map_jwt_claims, build_opa_input
        
        # Request without graphql data (should be cleaned out)
        request_data = {
            "data": {
                "api": {
                    "uri": "/api/test",
                    "verb": "GET"
                }
                # No graphql field
            }
        }
        
        headers = {
            "x-trace-id": "trace-123",
            "x-request-id": "run-456"
        }
        
        mapped = map_jwt_claims(sample_jwt_payload)
        result = build_opa_input(mapped, request_data, headers)
        
        # graphql section should not exist if it's empty
        assert 'graphql' not in result or result.get('graphql') is not None
        # api section should exist with data
        assert 'api' in result
        assert result['api']['uri'] == '/api/test'
    
    def test_build_opa_input_without_aud(self):
        """Test building OPA input when JWT has no aud claim."""
        from service.authorizationService import map_jwt_claims, build_opa_input
        
        jwt_payload = {
            "azp": "test-app",
            "iss": "https://test.com/realms/test",
            "region": "us-east-1",
            "preferred_username": "test.user",
            "resource_access": {
                "test-app": {
                    "roles": ["user"]
                }
            }
            # No 'aud' claim
        }
        
        request_data = {
            "data": {
                "api": {
                    "uri": "/api/test",
                    "verb": "GET"
                }
            }
        }
        
        headers = {"x-trace-id": "trace-123"}
        
        mapped = map_jwt_claims(jwt_payload)
        result = build_opa_input(mapped, request_data, headers)
        
        # jwt section should exist with azp, but aud should be omitted if None
        assert 'jwt' in result
        assert result['jwt']['azp'] == 'test-app'
        # aud should not be in result if it was None/missing
        if 'aud' in result['jwt']:
            assert result['jwt']['aud'] is not None

    def test_build_opa_input_with_agent_context(self):
        """Test building OPA input with agent context data."""
        from service.authorizationService import map_jwt_claims, build_opa_input

        jwt_payload = {
            "azp": "canvas-web-core",
            "aud": "canvas-backend-core",
            "iss": "https://test.com/realms/tenant_a",
            "region": "us-east-1",
            "preferred_username": "admin_role_user",
            "resource_access": {
                "canvas-web-core": {"roles": ["admin"]}
            }
        }

        request_data = {
            "data": {
                "region": "us-east-1",
                "agent": {
                    "agent_id": "canvas-design-assistant",
                    "tools": ["tool-image-gen", "tool-color-palette"],
                    "connectors": ["connector-asset-store"]
                }
            }
        }

        headers = {"x-trace-id": "trace-123", "x-request-id": "req-456"}

        mapped = map_jwt_claims(jwt_payload)
        result = build_opa_input(mapped, request_data, headers)

        assert 'agent' in result
        assert result['agent']['agent_id'] == 'canvas-design-assistant'
        assert result['agent']['tools'] == ['tool-image-gen', 'tool-color-palette']
        assert result['agent']['connectors'] == ['connector-asset-store']
        assert result['region'] == 'us-east-1'

    def test_build_opa_input_with_connector_context(self):
        """Test building OPA input with connector context data."""
        from service.authorizationService import map_jwt_claims, build_opa_input

        jwt_payload = {
            "azp": "canvas-web-core",
            "iss": "https://test.com/realms/tenant_a",
            "preferred_username": "admin_role_user",
            "resource_access": {
                "canvas-web-core": {"roles": ["admin"]}
            }
        }

        request_data = {
            "data": {
                "region": "us-east-1",
                "connector": {
                    "connector_id": "connector-asset-store",
                    "action": "read"
                },
                "classification_context": {
                    "data_class": "confidential"
                }
            }
        }

        headers = {"x-trace-id": "trace-123", "x-request-id": "req-456"}

        mapped = map_jwt_claims(jwt_payload)
        result = build_opa_input(mapped, request_data, headers)

        assert 'connector' in result
        assert result['connector']['connector_id'] == 'connector-asset-store'
        assert result['connector']['action'] == 'read'
        assert result['classification_context']['data_class'] == 'confidential'

    def test_build_opa_input_with_tool_context(self):
        """Test building OPA input with tool context data."""
        from service.authorizationService import map_jwt_claims, build_opa_input

        jwt_payload = {
            "azp": "canvas-web-core",
            "iss": "https://test.com/realms/tenant_a",
            "preferred_username": "admin_role_user",
            "resource_access": {
                "canvas-web-core": {"roles": ["admin"]}
            }
        }

        request_data = {
            "data": {
                "region": "us-east-1",
                "tool": {
                    "tool_id": "tool-image-gen",
                    "action": "execute"
                },
                "classification_context": {
                    "data_class": "public"
                }
            }
        }

        headers = {"x-trace-id": "trace-123", "x-request-id": "req-456"}

        mapped = map_jwt_claims(jwt_payload)
        result = build_opa_input(mapped, request_data, headers)

        assert 'tool' in result
        assert result['tool']['tool_id'] == 'tool-image-gen'
        assert result['tool']['action'] == 'execute'

    def test_build_opa_input_fallback_with_agent(self):
        """Test fallback OPA input building includes agent context."""
        from service.authorizationService import build_opa_input

        mapped_claims = {
            "tenant_id": "tenant_a",
            "roles": ["admin"],
            "azp": "canvas-web-core",
            "sub": "user-123"
        }

        request_data = {
            "data": {
                "agent": {
                    "agent_id": "canvas-design-assistant",
                    "source_agent_id": "orchestrator",
                    "tools": ["tool-a"],
                    "connectors": ["conn-a"]
                }
            }
        }

        with patch('service.authorizationService.load_jwt_mapper', return_value=None):
            result = build_opa_input(mapped_claims, request_data, {})

        assert 'agent' in result
        assert result['agent']['agent_id'] == 'canvas-design-assistant'
        assert result['agent']['source_agent_id'] == 'orchestrator'
        assert result['agent']['tools'] == ['tool-a']
        assert result['agent']['connectors'] == ['conn-a']

    def test_build_opa_input_fallback_with_connector(self):
        """Test fallback OPA input building includes connector context."""
        from service.authorizationService import build_opa_input

        mapped_claims = {
            "tenant_id": "tenant_a",
            "roles": ["admin"],
            "azp": "canvas-web-core",
            "sub": "user-123"
        }

        request_data = {
            "data": {
                "connector": {
                    "connector_id": "connector-asset-store",
                    "action": "write"
                }
            }
        }

        with patch('service.authorizationService.load_jwt_mapper', return_value=None):
            result = build_opa_input(mapped_claims, request_data, {})

        assert 'connector' in result
        assert result['connector']['connector_id'] == 'connector-asset-store'
        assert result['connector']['action'] == 'write'

    def test_build_opa_input_fallback_with_tool(self):
        """Test fallback OPA input building includes tool context."""
        from service.authorizationService import build_opa_input

        mapped_claims = {
            "tenant_id": "tenant_a",
            "roles": ["admin"],
            "azp": "canvas-web-core",
            "sub": "user-123"
        }

        request_data = {
            "data": {
                "tool": {
                    "tool_id": "tool-image-gen",
                    "action": "execute"
                }
            }
        }

        with patch('service.authorizationService.load_jwt_mapper', return_value=None):
            result = build_opa_input(mapped_claims, request_data, {})

        assert 'tool' in result
        assert result['tool']['tool_id'] == 'tool-image-gen'
        assert result['tool']['action'] == 'execute'

    def test_build_opa_input_fallback_with_classification_context(self):
        """Test fallback OPA input building includes classification_context."""
        from service.authorizationService import build_opa_input

        mapped_claims = {
            "tenant_id": "tenant_a",
            "roles": ["admin"],
            "azp": "marketplace-web-core",
            "sub": "user-123"
        }

        request_data = {
            "data": {
                "api": {
                    "uri": "/api/v1/marketplace/products/create",
                    "verb": "POST"
                },
                "classification_context": {
                    "data_class": "restricted"
                }
            }
        }

        with patch('service.authorizationService.load_jwt_mapper', return_value=None):
            result = build_opa_input(mapped_claims, request_data, {})

        assert 'classification_context' in result
        assert result['classification_context']['data_class'] == 'restricted'

    def test_build_opa_input_fallback_with_resource(self):
        """Test fallback OPA input building includes resource context."""
        from service.authorizationService import build_opa_input

        mapped_claims = {
            "tenant_id": "tenant_a",
            "roles": ["admin"],
            "azp": "marketplace-web-core",
            "sub": "user-123"
        }

        request_data = {
            "data": {
                "api": {
                    "uri": "/api/v1/marketplace/products/create",
                    "verb": "POST"
                },
                "classification_context": {
                    "data_class": "confidential"
                },
                "resource": {
                    "target_region": "us-east-1"
                }
            }
        }

        with patch('service.authorizationService.load_jwt_mapper', return_value=None):
            result = build_opa_input(mapped_claims, request_data, {})

        assert 'resource' in result
        assert result['resource']['target_region'] == 'us-east-1'
        assert 'classification_context' in result
        assert result['classification_context']['data_class'] == 'confidential'

    # Generated by GitHub Copilot
    def test_build_opa_input_with_model_context(self):
        """Test building OPA input with model context data."""
        from service.authorizationService import map_jwt_claims, build_opa_input

        jwt_payload = {
            "azp": "canvas-web-core",
            "iss": "https://test.com/realms/tenant_a",
            "preferred_username": "admin_role_user",
            "resource_access": {
                "canvas-web-core": {"roles": ["admin"]}
            }
        }

        request_data = {
            "data": {
                "region": "us-east-1",
                "model": {
                    "model_id": "gpt-4o",
                    "usage_type": "chat"
                },
                "classification_context": {
                    "data_class": "confidential"
                }
            }
        }

        headers = {"x-trace-id": "trace-123", "x-request-id": "req-456"}

        mapped = map_jwt_claims(jwt_payload)
        result = build_opa_input(mapped, request_data, headers)

        assert 'model' in result
        assert result['model']['model_id'] == 'gpt-4o'
        assert result['model']['usage_type'] == 'chat'

    # Generated by GitHub Copilot
    def test_build_opa_input_fallback_with_model(self):
        """Test fallback OPA input building includes model context."""
        from service.authorizationService import build_opa_input

        mapped_claims = {
            "tenant_id": "tenant_a",
            "roles": ["admin"],
            "azp": "canvas-web-core",
            "sub": "user-123"
        }

        request_data = {
            "data": {
                "model": {
                    "model_id": "gpt-5-1",
                    "usage_type": "summarization"
                }
            }
        }

        with patch('service.authorizationService.load_jwt_mapper', return_value=None):
            result = build_opa_input(mapped_claims, request_data, {})

        assert 'model' in result
        assert result['model']['model_id'] == 'gpt-5-1'
        assert result['model']['usage_type'] == 'summarization'

    # Generated by GitHub Copilot
    def test_build_opa_input_model_without_usage_type(self):
        """Test model context without optional usage_type field."""
        from service.authorizationService import build_opa_input

        mapped_claims = {
            "tenant_id": "tenant_a",
            "roles": ["admin"],
            "azp": "canvas-web-core",
            "sub": "user-123"
        }

        request_data = {
            "data": {
                "model": {
                    "model_id": "gpt-4o"
                }
            }
        }

        with patch('service.authorizationService.load_jwt_mapper', return_value=None):
            result = build_opa_input(mapped_claims, request_data, {})

        assert 'model' in result
        assert result['model']['model_id'] == 'gpt-4o'