"""
Tests for middleware.auditLogging module.
"""
import json
import pytest
import uuid
from unittest.mock import patch, MagicMock, AsyncMock
from fastapi.testclient import TestClient
import jwt as pyjwt


class TestAuditLoggingMiddleware:
    """Test suite for AuditLoggingMiddleware dispatch logic."""

    @pytest.fixture
    def client(self):
        """Create test client with mocked dependencies."""
        with patch('app.main.fetch_realm_public_key') as mock_key, \
             patch('config.config.get_config') as mock_config, \
             patch('app.main.validate_issuer') as mock_validate:
            mock_key.return_value = "-----BEGIN PUBLIC KEY-----\nMOCK_KEY\n-----END PUBLIC KEY-----"
            mock_validate.return_value = True
            mock_config.return_value = {
                'logLevel': 'INFO',
                'cors': {'origins': ['http://localhost:3000']},
                'apiFeatures': {'enableSecurityHeaders': False},
                'keycloak': {'url': 'https://test.com', 'realm': 'test-realm'},
                'opa': {'url': 'http://opa:8181', 'authzPolicy': '/v1/data/authz/decision'},
                'kafka': {'auditTopic': 'secgov.audit.events'},
            }
            from app.main import app
            yield TestClient(app)

    @pytest.fixture
    def valid_token(self):
        return "Bearer eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.test.signature"

    @pytest.fixture
    def trace_headers(self):
        return {
            "x-trace-id": "550e8400-e29b-41d4-a716-446655440000",
            "x-request-id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
        }

    @pytest.fixture
    def authed_decode(self):
        return {
            "iss": "https://test.com/realms/tenant_a",
            "preferred_username": "test.user",
            "azp": "decision-api",
            "realm_access": {"roles": ["admin"]},
        }

    # ── Middleware skips non-decide paths ─────────────────────────────────

    def test_skips_health_endpoint(self, client):
        """GET /v1/policies/health should NOT trigger audit middleware."""
        with patch('middleware.auditLogging._publish_audit_event') as mock_pub, \
             patch('service.authorizationService.health_check_service') as mock_health:
            mock_health.return_value = {
                "status": "healthy",
                "timestamp": 1000,
                "dependencies": {"opa": "up", "jwt_mapper": "up"},
            }

            response = client.get("/v1/policies/health")
            assert response.status_code == 200
            mock_pub.assert_not_called()

    # ── Middleware publishes service-layer audit event ────────────────────

    def test_publishes_service_audit_event_on_allow(self, client, valid_token, trace_headers, authed_decode):
        """Rich audit event from service layer should be published by middleware."""
        fake_audit_event = {"event_id": "svc-event-1", "decision": "allow"}

        def mock_evaluate(jwt_payload, request_data, headers=None, audit_sink=None):
            if audit_sink is not None:
                audit_sink.audit_event = fake_audit_event
            return {
                "decision": "allow",
                "reasons": [],
                "waivers_applied": [],
                "tenant_id": "tenant_a",
                "policy_version": "v1.0.0",
                "timestamp": 1000000000,
            }

        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service', side_effect=mock_evaluate), \
             patch('middleware.auditLogging._publish_audit_event') as mock_pub:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode

            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/api/v1/test", "verb": "GET"}}},
                headers={**trace_headers, "Authorization": valid_token},
            )

            assert resp.status_code == 200
            mock_pub.assert_called_once_with(fake_audit_event)

    # ── Middleware builds rejection event for 400 ────────────────────────

    def test_builds_rejection_event_on_validation_400(self, client, valid_token, trace_headers, authed_decode):
        """Validation 400 should produce a rejection audit event."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('middleware.auditLogging._publish_audit_event') as mock_pub:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode

            resp = client.post(
                "/v1/policies/decide",
                json={"data": {}},
                headers={**trace_headers, "Authorization": valid_token},
            )

            assert resp.status_code == 400
            mock_pub.assert_called_once()
            audit_event = mock_pub.call_args[0][0]
            assert audit_event["decision"] == "deny"
            assert audit_event["event_type"] == "policy.decision.made.denied"
            assert audit_event["denial_reasons"][0]["code"] == "INPUT_VALIDATION_FAILED"
            assert audit_event["denial_reasons"][0]["source"] == "input_validation"

    # ── Middleware builds rejection event for 401 ────────────────────────

    def test_builds_rejection_event_on_auth_401(self, client, trace_headers):
        """401 auth failure should produce a rejection audit event."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('middleware.auditLogging._publish_audit_event') as mock_pub:
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.side_effect = pyjwt.InvalidTokenError("bad token")

            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/api/v1/test", "verb": "GET"}}},
                headers={**trace_headers, "Authorization": "Bearer invalid.token"},
            )

            assert resp.status_code == 401
            mock_pub.assert_called_once()
            audit_event = mock_pub.call_args[0][0]
            assert audit_event["decision"] == "deny"
            assert audit_event["denial_reasons"][0]["code"] == "AUTHENTICATION_FAILED"
            assert audit_event["denial_reasons"][0]["source"] == "authentication"

    # ── Middleware does not audit successful requests with no service event ─

    def test_skips_audit_on_200_without_service_event(self, client, valid_token, trace_headers, authed_decode):
        """200 response with no audit_event on request.state should NOT build rejection event."""
        with patch('jwt.decode') as mock_decode, \
             patch('jwt.get_unverified_header') as mock_header, \
             patch('app.main.validate_issuer') as mock_validate, \
             patch('service.authorizationService.evaluate_authorization_service') as mock_svc, \
             patch('middleware.auditLogging._publish_audit_event') as mock_pub:
            mock_validate.return_value = True
            mock_header.return_value = {"alg": "RS256"}
            mock_decode.return_value = authed_decode
            mock_svc.return_value = {
                "decision": "allow",
                "reasons": [],
                "waivers_applied": [],
                "tenant_id": "tenant_a",
                "policy_version": "v1.0.0",
                "timestamp": 1000000000,
            }

            resp = client.post(
                "/v1/policies/decide",
                json={"data": {"api": {"uri": "/api/v1/test", "verb": "GET"}}},
                headers={**trace_headers, "Authorization": valid_token},
            )

            assert resp.status_code == 200
            # No audit_event set by mock, and status is 200 → no publish
            mock_pub.assert_not_called()


class TestBuildRejectionAuditEvent:
    """Test suite for _build_rejection_audit_event helper."""

    def test_extracts_actor_from_jwt(self):
        """Rejection event should decode JWT (unverified) for actor fields."""
        from middleware.auditLogging import _build_rejection_audit_event

        token_payload = {
            "iss": "https://keycloak.com/realms/my-tenant",
            "preferred_username": "alice",
            "azp": "my-app",
            "aud": "backend",
            "resource_access": {"my-app": {"roles": ["viewer"]}},
        }
        token = pyjwt.encode(token_payload, "secret", algorithm="HS256")

        mock_request = MagicMock()
        mock_request.headers = {
            "authorization": f"Bearer {token}",
            "x-trace-id": "trace-1",
            "x-request-id": "req-1",
        }

        body = json.dumps({"data": {"api": {"uri": "/test", "verb": "GET"}}}).encode()

        event = _build_rejection_audit_event(
            request=mock_request,
            body_bytes=body,
            status_code=400,
            evaluation_time_ms=5.0,
        )

        assert event["actor_id"] == "alice"
        assert event["actor_roles"] == ["viewer"]
        assert event["tenant_id"] == "my-tenant"
        assert event["client_azp"] == "my-app"
        assert event["trace_id"] == "trace-1"
        assert event["request_id"] == "req-1"
        assert event["resource_type"] == "api"
        assert event["resource_id"] == "/test"
        assert event["action"] == "GET"

    def test_handles_invalid_jwt_gracefully(self):
        """Rejection event with invalid JWT should use defaults."""
        from middleware.auditLogging import _build_rejection_audit_event

        mock_request = MagicMock()
        mock_request.headers = {
            "authorization": "Bearer not-a-valid-jwt",
            "x-trace-id": "trace-2",
        }

        body = json.dumps({"data": {}}).encode()

        event = _build_rejection_audit_event(
            request=mock_request,
            body_bytes=body,
            status_code=401,
            evaluation_time_ms=1.0,
        )

        assert event["actor_id"] is None
        assert event["actor_roles"] == []
        assert event["tenant_id"] == "unknown"
        assert event["decision"] == "deny"
        assert event["denial_reasons"][0]["code"] == "AUTHENTICATION_FAILED"

    def test_handles_malformed_body_gracefully(self):
        """Rejection event with unparseable body should still produce event."""
        from middleware.auditLogging import _build_rejection_audit_event

        mock_request = MagicMock()
        mock_request.headers = {"x-trace-id": "trace-3"}

        event = _build_rejection_audit_event(
            request=mock_request,
            body_bytes=b"not json",
            status_code=400,
            evaluation_time_ms=0.5,
        )

        assert event is not None
        assert event["resource_type"] == "unknown"
        assert event["payload"]["request_payload"] is None

    def test_500_produces_system_error_event(self):
        """Status 500 should produce event with INTERNAL_SERVER_ERROR code."""
        from middleware.auditLogging import _build_rejection_audit_event

        mock_request = MagicMock()
        mock_request.headers = {}

        event = _build_rejection_audit_event(
            request=mock_request,
            body_bytes=b"{}",
            status_code=500,
            evaluation_time_ms=100.0,
        )

        assert event["denial_reasons"][0]["code"] == "INTERNAL_SERVER_ERROR"
        assert event["denial_reasons"][0]["source"] == "system"

    def test_event_has_consistent_schema_fields(self):
        """Rejection event should match the same schema as service-layer events."""
        from middleware.auditLogging import _build_rejection_audit_event

        mock_request = MagicMock()
        mock_request.headers = {}

        event = _build_rejection_audit_event(
            request=mock_request,
            body_bytes=json.dumps({"data": {"agent": {"agent_id": "a1"}}}).encode(),
            status_code=400,
            evaluation_time_ms=2.0,
        )

        # Envelope fields
        assert "event_id" in event
        assert uuid.UUID(event["event_id"])  # valid UUID
        assert "event_type" in event
        assert "event_version" in event
        assert "timestamp" in event
        # Tracing
        assert "trace_id" in event
        assert "request_id" in event
        # Payload (request/response only)
        assert "payload" in event
        assert "request_payload" in event["payload"]
        assert "response_payload" in event["payload"]
        # Decision context (top-level)
        assert "decision_id" in event
        assert uuid.UUID(event["decision_id"])  # valid UUID
        assert "waivers_applied" in event
        # Provenance
        assert "service" in event
        assert "region" in event
        # Integrity
        assert "previous_event_hash" in event
        assert "signature" in event
        # Agent context from body (top-level)
        assert event["agent_id"] == "a1"


class TestPublishAuditEvent:
    """Test suite for _publish_audit_event and _async_publish (moved from service)."""

    @pytest.fixture(autouse=True)
    def mock_audit_publish(self):
        """Override conftest autouse mock — let real _publish_audit_event run."""
        yield

    def test_publish_dispatches_to_kafka(self):
        """_publish_audit_event should call _async_publish with the configured topic."""
        from middleware.auditLogging import _publish_audit_event

        audit_event = {"event_id": "test-id", "tenant_id": "tenant_a"}

        with patch('middleware.auditLogging._async_publish', new_callable=AsyncMock) as mock_pub, \
             patch('middleware.auditLogging.get_config') as mock_config:
            mock_config.return_value = {"kafka": {"auditTopic": "my-audit-topic"}}

            _publish_audit_event(audit_event)

            mock_pub.assert_called_once_with("my-audit-topic", audit_event)

    def test_publish_uses_default_topic(self):
        """Should default to 'secgov.audit.events' when auditTopic is not configured."""
        from middleware.auditLogging import _publish_audit_event

        audit_event = {"event_id": "test-id", "tenant_id": "tenant_a"}

        with patch('middleware.auditLogging._async_publish', new_callable=AsyncMock) as mock_pub, \
             patch('middleware.auditLogging.get_config') as mock_config:
            mock_config.return_value = {"kafka": {}}

            _publish_audit_event(audit_event)

            mock_pub.assert_called_once_with("secgov.audit.events", audit_event)

    def test_publish_skips_when_kafka_not_configured(self):
        """Should skip publishing when kafka config is absent."""
        from middleware.auditLogging import _publish_audit_event

        with patch('middleware.auditLogging._async_publish', new_callable=AsyncMock) as mock_pub, \
             patch('middleware.auditLogging.get_config') as mock_config:
            mock_config.return_value = {}

            _publish_audit_event({"event_id": "x"})

            mock_pub.assert_not_called()

    def test_publish_logs_error_on_failure(self):
        """_publish_audit_event should log and swallow exceptions."""
        from middleware.auditLogging import _publish_audit_event

        with patch('middleware.auditLogging._async_publish', side_effect=Exception("boom")), \
             patch('middleware.auditLogging.get_config') as mock_config, \
             patch('middleware.auditLogging.logger') as mock_logger:
            mock_config.return_value = {"kafka": {"auditTopic": "t"}}

            _publish_audit_event({"event_id": "x"})

            mock_logger.error.assert_called()

    @pytest.mark.asyncio
    async def test_async_publish_sends_message(self):
        """_async_publish should call send_message on the singleton producer."""
        from middleware.auditLogging import _async_publish

        mock_producer = AsyncMock()
        mock_producer.send_message = AsyncMock()

        with patch('middleware.auditLogging.KafkaProducerAdapter') as MockAdapter:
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
        from middleware.auditLogging import _async_publish
        from data.kafkaProducerAdapter import KafkaProducerError

        mock_producer = AsyncMock()
        mock_producer.send_message = AsyncMock(side_effect=KafkaProducerError("delivery fail"))

        with patch('middleware.auditLogging.KafkaProducerAdapter') as MockAdapter, \
             patch('middleware.auditLogging.logger') as mock_logger:
            MockAdapter.get_instance = AsyncMock(return_value=mock_producer)

            await _async_publish("audit-topic", {"event_id": "e1", "tenant_id": "t1"})

            mock_logger.error.assert_called()
