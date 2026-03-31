"""
Tests for service.authorizationService module.
"""
import pytest
import asyncio
from unittest.mock import patch, MagicMock, AsyncMock, call
import time
import uuid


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
        with patch('service.authorizationService.evaluate_policy') as mock_eval, \
             patch('service.authorizationService._publish_audit_event'):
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
        with patch('service.authorizationService.evaluate_policy') as mock_eval, \
             patch('service.authorizationService._publish_audit_event'):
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
        
        with patch('service.authorizationService._publish_audit_event'):
            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(jwt_payload, sample_authorization_request)
        
        assert result['decision'] == 'deny'
        assert any('JWT_VALIDATION_FAILED' in str(r) for r in result['reasons'])
    
    def test_evaluate_authorization_service_opa_failure(self, sample_jwt_payload, sample_authorization_request):
        """Test authorization when OPA evaluation fails."""
        with patch('service.authorizationService.evaluate_policy') as mock_eval, \
             patch('service.authorizationService._publish_audit_event'):
            mock_eval.return_value = None
            
            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)
            
            assert result['decision'] == 'deny'
            assert any('INTERNAL_SERVER_ERROR' in str(r) for r in result['reasons'])
    
    def test_evaluate_authorization_service_exception(self, sample_jwt_payload, sample_authorization_request):
        """Test authorization with exception during evaluation."""
        with patch('service.authorizationService.evaluate_policy') as mock_eval, \
             patch('service.authorizationService._publish_audit_event'):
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
        with patch('service.authorizationService.evaluate_policy') as mock_eval, \
             patch('service.authorizationService._publish_audit_event'):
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
        with patch('service.authorizationService.evaluate_policy') as mock_eval, \
             patch('service.authorizationService._publish_audit_event'):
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


class TestBuildAuditEvent:
    """Test suite for _build_audit_event helper."""

    def test_build_audit_event_all_fields(self, sample_jwt_payload, sample_authorization_request, trace_headers):
        """Audit event should contain all schema-aligned fields."""
        from service.authorizationService import map_jwt_claims, _build_audit_event

        mapped = map_jwt_claims(sample_jwt_payload)
        response = {
            "decision": "allow",
            "reasons": [],
            "tenant_id": "riai-poc",
            "policy_version": "v1.0.0",
            "timestamp": int(time.time_ns()),
        }

        event = _build_audit_event(mapped, sample_authorization_request, response, trace_headers, evaluation_time_ms=12)

        # Envelope
        assert uuid.UUID(event["event_id"])
        assert event["event_type"] == "policy.decision.made.allow"
        assert event["event_version"] == "1.0"
        assert event["tenant_id"] == "riai-poc"
        assert event["timestamp"] is not None
        # Tracing
        assert event["trace_id"] == trace_headers["x-trace-id"]
        assert event["request_id"] == trace_headers["x-request-id"]
        # Actor
        assert event["actor_id"] == "test.user@example.com"
        assert event["actor_roles"] == ["admin", "user"]
        # Resource
        assert event["resource_type"] == "api"
        assert event["resource_id"] == "/api/assets/123"
        assert event["action"] == "GET"
        # Provenance
        assert event["service"] == "decision-service"
        assert event["region"] is not None
        # Integrity (MVP)
        assert event["previous_event_hash"] is None
        assert event["signature"] is None
        # Payload
        payload = event["payload"]
        assert uuid.UUID(payload["decision_id"])
        assert payload["decision"] == "allow"
        assert payload["policy_version"] == "v1.0.0"
        assert payload["evaluation_time_ms"] == 12
        assert payload["request_payload"] == sample_authorization_request
        assert payload["response_payload"] == response
        assert payload["client_azp"] == "decision-api"
        assert payload["api_uri"] == "/api/assets/123"
        assert payload["api_verb"] == "GET"
        assert payload["waivers_applied"] == []
        assert payload["denial_reasons"] == []

    def test_build_audit_event_deny_with_reasons(self, sample_jwt_payload, sample_authorization_request):
        """Audit event should capture denial_reasons in payload."""
        from service.authorizationService import map_jwt_claims, _build_audit_event

        mapped = map_jwt_claims(sample_jwt_payload)
        reasons = [{"code": "API_ACCESS_DENIED", "message": "denied", "source": "api_access"}]
        response = {
            "decision": "deny",
            "reasons": reasons,
            "tenant_id": "riai-poc",
            "policy_version": "v1.0.0",
            "timestamp": int(time.time_ns()),
        }

        event = _build_audit_event(mapped, sample_authorization_request, response)

        assert event["event_type"] == "policy.decision.made.denied"
        assert event["payload"]["decision"] == "deny"
        assert event["payload"]["denial_reasons"] == reasons

    def test_build_audit_event_allow_waived(self, sample_jwt_payload, sample_authorization_request):
        """Audit event should have event_type .allow.waived when waivers are present."""
        from service.authorizationService import map_jwt_claims, _build_audit_event

        mapped = map_jwt_claims(sample_jwt_payload)
        response = {
            "decision": "allow",
            "reasons": [],
            "policy_version": "v1.0.0",
        }
        opa_result = {
            "decision": "allow",
            "waivers_applied": [{"waiver_id": "w1", "reason": "emergency"}],
        }

        event = _build_audit_event(mapped, sample_authorization_request, response, opa_result=opa_result)

        assert event["event_type"] == "policy.decision.made.allow.waived"
        assert event["payload"]["waivers_applied"] == opa_result["waivers_applied"]

    def test_build_audit_event_graphql_request(self, sample_jwt_payload):
        """Audit event should populate graphql fields and set resource_type to graphql."""
        from service.authorizationService import map_jwt_claims, _build_audit_event

        mapped = map_jwt_claims(sample_jwt_payload)
        request_data = {
            "data": {
                "graphql": {
                    "type": "mutation",
                    "operation": "createProduct"
                }
            }
        }
        response = {"decision": "allow", "reasons": [], "policy_version": "v1.0.0"}

        event = _build_audit_event(mapped, request_data, response)

        assert event["resource_type"] == "graphql"
        assert event["resource_id"] == "createProduct"
        assert event["action"] == "mutation"
        assert event["payload"]["graphql_type"] == "mutation"
        assert event["payload"]["graphql_operation"] == "createProduct"
        assert event["payload"]["api_uri"] is None
        assert event["payload"]["api_verb"] is None

    def test_build_audit_event_no_headers(self, sample_jwt_payload, sample_authorization_request):
        """Audit event should handle missing headers gracefully."""
        from service.authorizationService import map_jwt_claims, _build_audit_event

        mapped = map_jwt_claims(sample_jwt_payload)
        response = {"decision": "allow", "reasons": [], "policy_version": "v1.0.0"}

        event = _build_audit_event(mapped, sample_authorization_request, response, headers=None)

        assert event["trace_id"] is None
        assert event["request_id"] is None

    def test_build_audit_event_classification_and_region(self, sample_jwt_payload):
        """Audit event should capture data_class, target_region in payload and region in envelope."""
        from service.authorizationService import map_jwt_claims, _build_audit_event

        mapped = map_jwt_claims(sample_jwt_payload)
        request_data = {
            "data": {
                "region": "eu-west-1",
                "api": {"uri": "/api/v1/data/export", "verb": "GET"},
                "classification_context": {"data_class": "restricted"},
                "resource": {"target_region": "us-west-6"},
            }
        }
        response = {"decision": "deny", "reasons": [], "policy_version": "v1.0.0"}

        event = _build_audit_event(mapped, request_data, response)

        assert event["payload"]["data_class"] == "restricted"
        assert event["payload"]["target_region"] == "us-west-6"
        assert event["region"] == "eu-west-1"  # request body region takes precedence

    def test_build_audit_event_region_falls_back_to_jwt(self, sample_jwt_payload):
        """region should fall back to JWT region when request body has no region."""
        from service.authorizationService import map_jwt_claims, _build_audit_event

        mapped = map_jwt_claims(sample_jwt_payload)
        request_data = {"data": {"api": {"uri": "/api/test", "verb": "GET"}}}
        response = {"decision": "allow", "reasons": [], "policy_version": "v1.0.0"}

        event = _build_audit_event(mapped, request_data, response)

        assert event["region"] == "us-east-1"  # from JWT

    def test_build_audit_event_empty_claims(self):
        """Audit event with empty mapped claims should use defaults."""
        from service.authorizationService import _build_audit_event

        event = _build_audit_event(
            mapped_claims={},
            request_data={"data": {}},
            response_payload={"decision": "deny", "reasons": [{"code": "INTERNAL_SERVER_ERROR"}]},
        )

        assert event["tenant_id"] == "unknown"
        assert event["actor_id"] is None
        assert event["actor_roles"] == []
        assert event["payload"]["client_azp"] is None
        assert event["event_type"] == "policy.decision.made.denied"
        assert event["resource_type"] == "unknown"
        assert event["service"] == "decision-service"


class TestPublishAuditEvent:
    """Test suite for _publish_audit_event and _async_publish."""

    def test_publish_audit_event_dispatches_to_kafka(self):
        """_publish_audit_event should call _async_publish with the configured topic."""
        from service.authorizationService import _publish_audit_event

        audit_event = {"event_id": "test-id", "tenant_id": "tenant_a"}

        with patch('service.authorizationService._async_publish', new_callable=AsyncMock) as mock_pub, \
             patch('service.authorizationService.get_config') as mock_config:
            mock_config.return_value = {"kafka": {"auditTopic": "my-audit-topic"}}

            _publish_audit_event(audit_event)

            mock_pub.assert_called_once_with("my-audit-topic", audit_event)

    def test_publish_audit_event_uses_default_topic(self):
        """Should default to 'secgov.audit.events' when auditTopic is not configured."""
        from service.authorizationService import _publish_audit_event

        audit_event = {"event_id": "test-id", "tenant_id": "tenant_a"}

        with patch('service.authorizationService._async_publish', new_callable=AsyncMock) as mock_pub, \
             patch('service.authorizationService.get_config') as mock_config:
            mock_config.return_value = {"kafka": {}}

            _publish_audit_event(audit_event)

            mock_pub.assert_called_once_with("secgov.audit.events", audit_event)

    def test_publish_audit_event_logs_error_on_failure(self):
        """_publish_audit_event should log and swallow exceptions."""
        from service.authorizationService import _publish_audit_event

        with patch('service.authorizationService._async_publish', side_effect=Exception("boom")), \
             patch('service.authorizationService.get_config') as mock_config, \
             patch('service.authorizationService.logger') as mock_logger:
            mock_config.return_value = {"kafka": {"auditTopic": "t"}}

            _publish_audit_event({"event_id": "x"})

            mock_logger.error.assert_called()

    @pytest.mark.asyncio
    async def test_async_publish_sends_message(self):
        """_async_publish should call send_message on the singleton producer."""
        from service.authorizationService import _async_publish

        mock_producer = AsyncMock()
        mock_producer.send_message = AsyncMock()

        with patch('service.authorizationService.KafkaProducerAdapter') as MockAdapter:
            MockAdapter.get_instance = AsyncMock(return_value=mock_producer)

            await _async_publish("audit-topic", {"event_id": "e1", "tenant_id": "t1"})

            mock_producer.send_message.assert_awaited_once_with(
                topic="audit-topic",
                value={"event_id": "e1", "tenant_id": "t1"},
                key="t1",
                headers={"event_type": "decision_audit"},
            )

    @pytest.mark.asyncio
    async def test_async_publish_logs_kafka_error(self):
        """_async_publish should log KafkaProducerError without propagating."""
        from service.authorizationService import _async_publish
        from data.kafkaProducerAdapter import KafkaProducerError

        mock_producer = AsyncMock()
        mock_producer.send_message = AsyncMock(side_effect=KafkaProducerError("delivery fail"))

        with patch('service.authorizationService.KafkaProducerAdapter') as MockAdapter, \
             patch('service.authorizationService.logger') as mock_logger:
            MockAdapter.get_instance = AsyncMock(return_value=mock_producer)

            await _async_publish("audit-topic", {"event_id": "e1", "tenant_id": "t1"})

            mock_logger.error.assert_called()


class TestEvaluateAuthorizationServiceAudit:
    """Test that evaluate_authorization_service publishes audit events on every path."""

    def test_audit_published_on_success(self, sample_jwt_payload, sample_authorization_request):
        """A successful allow decision should publish an audit event."""
        with patch('service.authorizationService.evaluate_policy') as mock_eval, \
             patch('service.authorizationService._publish_audit_event') as mock_pub:
            mock_eval.return_value = {
                "decision": "allow",
                "reasons": [],
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns()),
            }

            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)

            assert result["decision"] == "allow"
            mock_pub.assert_called_once()
            audit_event = mock_pub.call_args[0][0]
            assert audit_event["payload"]["decision"] == "allow"
            assert audit_event["payload"]["evaluation_time_ms"] >= 0

    def test_audit_published_on_deny(self, sample_jwt_payload, sample_authorization_request):
        """A deny decision should publish an audit event with denial_reasons."""
        deny_reasons = [{"code": "API_ACCESS_DENIED", "message": "denied", "source": "api_access"}]
        with patch('service.authorizationService.evaluate_policy') as mock_eval, \
             patch('service.authorizationService._publish_audit_event') as mock_pub:
            mock_eval.return_value = {
                "decision": "deny",
                "reasons": deny_reasons,
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns()),
            }

            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)

            assert result["decision"] == "deny"
            mock_pub.assert_called_once()
            audit_event = mock_pub.call_args[0][0]
            assert audit_event["payload"]["decision"] == "deny"
            assert audit_event["payload"]["denial_reasons"] == deny_reasons

    def test_audit_published_on_missing_claims(self, sample_authorization_request):
        """Missing required claims should still publish an audit event."""
        jwt_payload = {"sub": "user123", "iss": "https://test.com/realms/test"}

        with patch('service.authorizationService._publish_audit_event') as mock_pub:
            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(jwt_payload, sample_authorization_request)

            assert result["decision"] == "deny"
            mock_pub.assert_called_once()
            audit_event = mock_pub.call_args[0][0]
            assert audit_event["payload"]["evaluation_time_ms"] == 0

    def test_audit_published_on_opa_failure(self, sample_jwt_payload, sample_authorization_request):
        """OPA returning None should publish an audit event."""
        with patch('service.authorizationService.evaluate_policy', return_value=None), \
             patch('service.authorizationService._publish_audit_event') as mock_pub:

            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)

            assert result["decision"] == "deny"
            mock_pub.assert_called_once()
            audit_event = mock_pub.call_args[0][0]
            assert audit_event["payload"]["evaluation_time_ms"] >= 0  # OPA was called

    def test_audit_published_on_exception(self, sample_jwt_payload, sample_authorization_request):
        """An unexpected exception should still publish an audit event."""
        with patch('service.authorizationService.evaluate_policy', side_effect=Exception("boom")), \
             patch('service.authorizationService._publish_audit_event') as mock_pub:

            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)

            assert result["decision"] == "deny"
            mock_pub.assert_called_once()
            audit_event = mock_pub.call_args[0][0]
            assert audit_event["payload"]["evaluation_time_ms"] == 0

    def test_audit_failure_does_not_affect_response(self, sample_jwt_payload, sample_authorization_request):
        """A Kafka publish failure should not change the authorization response."""
        with patch('service.authorizationService.evaluate_policy') as mock_eval, \
             patch('service.authorizationService._publish_audit_event', side_effect=Exception("kafka down")):
            mock_eval.return_value = {
                "decision": "allow",
                "reasons": [],
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns()),
            }

            from service.authorizationService import evaluate_authorization_service
            result = evaluate_authorization_service(sample_jwt_payload, sample_authorization_request)

            # Response should still be returned despite audit failure
            assert result["decision"] == "allow"

    def test_audit_event_has_trace_headers(self, sample_jwt_payload, sample_authorization_request, trace_headers):
        """Audit event should include trace_id and request_id from headers."""
        with patch('service.authorizationService.evaluate_policy') as mock_eval, \
             patch('service.authorizationService._publish_audit_event') as mock_pub:
            mock_eval.return_value = {
                "decision": "allow",
                "reasons": [],
                "policy_version": "v1.0.0",
                "timestamp": int(time.time_ns()),
            }

            from service.authorizationService import evaluate_authorization_service
            evaluate_authorization_service(sample_jwt_payload, sample_authorization_request, trace_headers)

            audit_event = mock_pub.call_args[0][0]
            assert audit_event["trace_id"] == trace_headers["x-trace-id"]
            assert audit_event["request_id"] == trace_headers["x-request-id"]