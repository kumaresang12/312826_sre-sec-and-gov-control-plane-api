"""
Tests for the waiver audit service (service/waiverAuditService.py).

Covers:
  - build_event envelope structure
  - emit_waiver_requested publishing
  - _safe_publish error handling
  - Actor/tenant/region resolution from JWT
"""
import pytest
from unittest.mock import patch, MagicMock


class TestBuildEvent:

    def test_should_build_event_with_all_fields(self):
        from service.waiverAuditService import build_event
        token = {
            "iss": "http://keycloak:8080/realms/tenant-abc",
            "preferred_username": "admin-user",
            "sub": "user-sub-id",
            "resource_access": {"client": {"roles": ["tenant-admin"]}},
            "azp": "client",
            "region": "us-west-2",
        }
        event = build_event(
            event_type="waiver.requested",
            action="created",
            waiver_id="waiver-uuid-123",
            token_payload=token,
            payload={"scope": {"resource_type": "connector"}},
            trace_id="trace-123",
            request_id="req-456",
        )
        assert event["event_type"] == "waiver.requested"
        assert event["resource_type"] == "waiver"
        assert event["resource_id"] == "waiver-uuid-123"
        assert event["action"] == "created"
        assert event["tenant_id"] == "tenant-abc"
        assert event["actor_id"] == "admin-user"
        assert event["trace_id"] == "trace-123"
        assert event["service"] == "waiver-service"
        assert event["region"] == "us-west-2"
        assert "event_id" in event
        assert event["payload"]["waiver_id"] == "waiver-uuid-123"
        assert event["payload"]["scope"]["resource_type"] == "connector"

    def test_should_use_explicit_tenant_id_over_jwt(self):
        from service.waiverAuditService import build_event
        event = build_event(
            event_type="waiver.requested",
            action="created",
            waiver_id="waiver-123",
            tenant_id="explicit-tenant",
            token_payload={"iss": "http://keycloak:8080/realms/jwt-tenant"},
        )
        assert event["tenant_id"] == "explicit-tenant"

    def test_should_handle_missing_token(self):
        from service.waiverAuditService import build_event
        event = build_event(
            event_type="waiver.requested",
            action="created",
            waiver_id="waiver-123",
        )
        assert event["tenant_id"] == "unknown"
        assert event["actor_id"] is None
        assert event["actor_roles"] == []
        assert event["region"] == "unknown"


class TestEmitWaiverRequested:

    def test_should_publish_event(self):
        from service.waiverAuditService import emit_waiver_requested
        with patch("service.waiverAuditService._safe_publish") as mock_pub:
            event = emit_waiver_requested(
                waiver_id="waiver-uuid",
                scope={"resource_type": "connector", "resource_id": "sfdc"},
                justification="test justification for the waiver",
                expires_at="2025-05-01T00:00:00+00:00",
                tenant_id="t-123",
                trace_id="trace-1",
            )
            mock_pub.assert_called_once()
            assert event["event_type"] == "waiver.requested"
            assert event["payload"]["status"] == "requested"
            assert event["payload"]["scope"]["resource_type"] == "connector"

    def test_should_not_raise_on_publish_failure(self):
        from service.waiverAuditService import emit_waiver_requested
        with patch("service.waiverAuditService._safe_publish", side_effect=Exception("boom")):
            event = emit_waiver_requested(
                waiver_id="waiver-uuid",
                scope={"resource_type": "connector", "resource_id": "sfdc"},
                justification="test justification for the waiver",
                expires_at="2025-05-01T00:00:00+00:00",
                tenant_id="t-123",
                trace_id="trace-1",
            )
            assert event["event_type"] == "waiver.requested"
            assert event["payload"]["status"] == "requested"
            assert event["payload"]["waiver_id"] == "waiver-uuid"


class TestSafePublish:

    def test_should_swallow_publish_errors(self):
        from service.waiverAuditService import _safe_publish
        with patch("service.waiverAuditService._audit_logging._publish_audit_event",
                    side_effect=Exception("kafka down")):
            # Should not raise
            _safe_publish({"event_type": "test"}, context="test")

    def test_should_call_publish_on_success(self):
        from service.waiverAuditService import _safe_publish
        with patch("service.waiverAuditService._audit_logging._publish_audit_event") as mock_pub:
            _safe_publish({"event_type": "test"}, context="test")
            mock_pub.assert_called_once_with({"event_type": "test"})
