"""Unit tests for service.evidencePackAuditService.

Covers all public emit helpers, envelope-builder edge cases, and the
``emit_validation_outcome`` router.

Every test patches ``service.evidencePackAuditService._publish_audit_event``
(imported from ``middleware.auditLogging``) to a ``MagicMock`` so Kafka is
never actually touched.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from service import evidencePackAuditService as audit_mod
from service.evidencePackAuditService import (
    EVENT_EXPORTED,
    EVENT_GENERATED,
    EVENT_GENERATING,
    EVENT_INCOMPLETE,
    EVENT_VALIDATED,
    EVENT_VALIDATING,
    build_event,
    emit_exported,
    emit_generated,
    emit_generating,
    emit_incomplete,
    emit_validated,
    emit_validating,
    emit_validation_outcome,
)


PACK_ID = "3fa85f64-5717-4562-b3fc-2c963f66afa6"

TOKEN_PAYLOAD = {
    "iss": "https://keycloak.example.com/realms/tenant-a",
    "sub": "user-sub-1",
    "preferred_username": "alice@example.com",
    "azp": "evidence-api",
    "region": "us-east-1",
    "resource_access": {"evidence-api": {"roles": ["operator", "auditor"]}},
}


@pytest.fixture
def patched_publish():
    with patch.object(audit_mod, "_publish_audit_event") as mock_publish:
        yield mock_publish


# ---------------------------------------------------------------------------
# build_event envelope tests
# ---------------------------------------------------------------------------


class TestBuildEvent:
    def test_builds_full_envelope_with_token(self):
        event = build_event(
            event_type=EVENT_GENERATING,
            action="generate",
            pack_id=PACK_ID,
            token_payload=TOKEN_PAYLOAD,
            tenant_id="tenant-a",
            payload={"parameters": {"control_set": "SOC2"}},
            trace_id="trace-1",
            request_id="req-1",
        )

        assert event["event_type"] == EVENT_GENERATING
        assert event["event_version"] == "1.0"
        assert event["tenant_id"] == "tenant-a"
        assert event["actor_id"] == "alice@example.com"
        assert "operator" in event["actor_roles"]
        assert event["resource_type"] == "evidence_pack"
        assert event["resource_id"] == PACK_ID
        assert event["action"] == "generate"
        assert event["payload"]["pack_id"] == PACK_ID
        assert event["payload"]["parameters"] == {"control_set": "SOC2"}
        assert event["trace_id"] == "trace-1"
        assert event["request_id"] == "req-1"
        assert event["service"] == "evidence-service"
        assert event["region"] == "us-east-1"
        assert event["previous_event_hash"] is None
        assert event["signature"] is None

    def test_tenant_derived_from_issuer_when_not_explicit(self):
        event = build_event(
            event_type=EVENT_GENERATED,
            action="generate",
            pack_id=PACK_ID,
            token_payload=TOKEN_PAYLOAD,
        )
        assert event["tenant_id"] == "tenant-a"

    def test_tenant_defaults_to_unknown_without_token(self):
        event = build_event(
            event_type=EVENT_GENERATED,
            action="generate",
            pack_id=PACK_ID,
        )
        assert event["tenant_id"] == "unknown"
        assert event["actor_id"] is None
        assert event["actor_roles"] == []
        assert event["region"] == "unknown"

    def test_payload_pack_id_not_overwritten_by_caller(self):
        event = build_event(
            event_type=EVENT_VALIDATED,
            action="validate",
            pack_id=PACK_ID,
            payload={"pack_id": "should-be-ignored", "validation_status": "complete"},
        )
        assert event["payload"]["pack_id"] == PACK_ID
        assert event["payload"]["validation_status"] == "complete"

    def test_roles_list_passed_directly_in_token(self):
        token = {"iss": "x", "preferred_username": "u", "roles": ["r1", "r2"]}
        event = build_event(
            event_type=EVENT_EXPORTED,
            action="export",
            pack_id=PACK_ID,
            token_payload=token,
        )
        assert event["actor_roles"] == ["r1", "r2"]

    def test_falls_back_to_sub_when_preferred_username_missing(self):
        token = {"iss": "x", "sub": "user-sub-1"}
        event = build_event(
            event_type=EVENT_EXPORTED,
            action="export",
            pack_id=PACK_ID,
            token_payload=token,
        )
        assert event["actor_id"] == "user-sub-1"

    def test_region_falls_back_when_token_lacks_region(self):
        token = {"iss": "x", "preferred_username": "u"}
        event = build_event(
            event_type=EVENT_EXPORTED,
            action="export",
            pack_id=PACK_ID,
            token_payload=token,
        )
        assert event["region"] == "unknown"


# ---------------------------------------------------------------------------
# Per-endpoint emitter tests
# ---------------------------------------------------------------------------


class TestEmitGenerating:
    def test_publishes_event_with_parameters(self, patched_publish):
        event = emit_generating(
            pack_id=PACK_ID,
            parameters={"control_set": "SOC2", "options": {"include_raw": True}},
            token_payload=TOKEN_PAYLOAD,
            tenant_id="tenant-a",
            trace_id="t1",
            request_id="r1",
        )
        patched_publish.assert_called_once()
        assert event["event_type"] == EVENT_GENERATING
        assert event["payload"]["parameters"]["control_set"] == "SOC2"
        assert event["payload"]["parameters"]["options"] == {"include_raw": True}
        assert event["payload"]["pack_id"] == PACK_ID
        assert event["action"] == "generate"

    def test_parameters_optional(self, patched_publish):
        event = emit_generating(pack_id=PACK_ID, token_payload=TOKEN_PAYLOAD)
        assert event["payload"]["parameters"] == {}
        patched_publish.assert_called_once()


class TestEmitGenerated:
    def test_publishes_generated(self, patched_publish):
        event = emit_generated(
            pack_id=PACK_ID,
            token_payload=TOKEN_PAYLOAD,
            tenant_id="tenant-a",
            trace_id="t1",
            request_id="r1",
        )
        patched_publish.assert_called_once()
        assert event["event_type"] == EVENT_GENERATED
        assert event["payload"] == {"pack_id": PACK_ID}


class TestEmitValidating:
    def test_publishes_validating(self, patched_publish):
        event = emit_validating(
            pack_id=PACK_ID,
            token_payload=TOKEN_PAYLOAD,
            tenant_id="tenant-a",
        )
        patched_publish.assert_called_once()
        assert event["event_type"] == EVENT_VALIDATING
        assert event["action"] == "validate"
        assert event["payload"] == {"pack_id": PACK_ID}


class TestEmitValidated:
    def test_publishes_validated_with_status(self, patched_publish):
        event = emit_validated(
            pack_id=PACK_ID,
            validation_status="complete",
            token_payload=TOKEN_PAYLOAD,
        )
        patched_publish.assert_called_once()
        assert event["event_type"] == EVENT_VALIDATED
        assert event["payload"]["validation_status"] == "complete"

    def test_validation_status_can_be_none(self, patched_publish):
        event = emit_validated(pack_id=PACK_ID, validation_status=None)
        assert event["payload"]["validation_status"] is None


class TestEmitIncomplete:
    def test_publishes_incomplete(self, patched_publish):
        event = emit_incomplete(pack_id=PACK_ID, token_payload=TOKEN_PAYLOAD)
        patched_publish.assert_called_once()
        assert event["event_type"] == EVENT_INCOMPLETE
        assert event["payload"] == {"pack_id": PACK_ID}


class TestEmitExported:
    def test_publishes_exported(self, patched_publish):
        event = emit_exported(
            pack_id=PACK_ID,
            token_payload=TOKEN_PAYLOAD,
            trace_id="t1",
            request_id="r1",
        )
        patched_publish.assert_called_once()
        assert event["event_type"] == EVENT_EXPORTED
        assert event["action"] == "export"
        assert event["payload"] == {"pack_id": PACK_ID}


class TestEmitValidationOutcome:
    def test_routes_incomplete_status_to_incomplete_event(self, patched_publish):
        event = emit_validation_outcome(
            pack_id=PACK_ID,
            validation_status="incomplete",
            token_payload=TOKEN_PAYLOAD,
        )
        assert event["event_type"] == EVENT_INCOMPLETE
        assert "validation_status" not in event["payload"]
        patched_publish.assert_called_once()

    def test_routes_incomplete_case_insensitive(self, patched_publish):
        event = emit_validation_outcome(
            pack_id=PACK_ID,
            validation_status="  INCOMPLETE  ",
        )
        assert event["event_type"] == EVENT_INCOMPLETE

    def test_other_status_routes_to_validated_with_status(self, patched_publish):
        event = emit_validation_outcome(
            pack_id=PACK_ID,
            validation_status="complete",
            token_payload=TOKEN_PAYLOAD,
        )
        assert event["event_type"] == EVENT_VALIDATED
        assert event["payload"]["validation_status"] == "complete"

    def test_none_status_routes_to_validated(self, patched_publish):
        event = emit_validation_outcome(pack_id=PACK_ID, validation_status=None)
        assert event["event_type"] == EVENT_VALIDATED
        assert event["payload"]["validation_status"] is None


# ---------------------------------------------------------------------------
# Defensive behaviour — publish errors must never propagate
# ---------------------------------------------------------------------------


class TestSafePublish:
    def test_publish_exception_is_swallowed(self):
        with patch.object(
            audit_mod,
            "_publish_audit_event",
            side_effect=RuntimeError("boom"),
        ) as mock_publish:
            # Should not raise
            event = emit_generated(pack_id=PACK_ID, token_payload=TOKEN_PAYLOAD)
            mock_publish.assert_called_once()
            assert event["event_type"] == EVENT_GENERATED
