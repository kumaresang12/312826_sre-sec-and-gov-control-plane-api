"""
Tests for the waiver schemas (schemas/waivers.py).

Covers:
  - WaiverScope validation (required fields, resource types, no wildcards)
  - CreateWaiverRequest validation (justification length, expiration, metadata size)
  - WaiverResponse serialisation
  - WaiverErrorResponse structure
"""

import pytest
from datetime import datetime, timedelta, timezone
from pydantic import ValidationError


class TestWaiverScope:

    def test_should_accept_valid_scope_with_required_fields(self):
        from schemas.waivers import WaiverScope
        scope = WaiverScope(
            resource_type="connector",
            resource_id="sfdc-connector-v2",
            action="execute",
        )
        assert scope.resource_type.value == "connector"
        assert scope.resource_id == "sfdc-connector-v2"
        assert scope.action == "execute"
        assert scope.classification is None
        assert scope.region is None

    def test_should_accept_scope_with_all_optional_fields(self):
        from schemas.waivers import WaiverScope
        scope = WaiverScope(
            resource_type="tool",
            resource_id="code-analysis-v3",
            action="execute",
            classification="restricted",
            region="us-west-2",
        )
        assert scope.classification.value == "restricted"
        assert scope.region == "us-west-2"

    def test_should_reject_invalid_resource_type(self):
        from schemas.waivers import WaiverScope
        with pytest.raises(ValidationError, match="resource_type"):
            WaiverScope(
                resource_type="invalid_type",
                resource_id="some-id",
                action="execute",
            )

    def test_should_reject_wildcard_in_resource_id(self):
        from schemas.waivers import WaiverScope
        with pytest.raises(ValidationError, match="Wildcard"):
            WaiverScope(
                resource_type="connector",
                resource_id="*",
                action="execute",
            )

    def test_should_reject_wildcard_in_action(self):
        from schemas.waivers import WaiverScope
        with pytest.raises(ValidationError, match="Wildcard"):
            WaiverScope(
                resource_type="connector",
                resource_id="sfdc-v2",
                action="*",
            )

    def test_should_reject_empty_resource_id(self):
        from schemas.waivers import WaiverScope
        with pytest.raises(ValidationError):
            WaiverScope(
                resource_type="connector",
                resource_id="",
                action="execute",
            )

    def test_should_reject_missing_action(self):
        from schemas.waivers import WaiverScope
        with pytest.raises(ValidationError):
            WaiverScope(
                resource_type="connector",
                resource_id="sfdc-v2",
            )

    def test_should_reject_invalid_classification(self):
        from schemas.waivers import WaiverScope
        with pytest.raises(ValidationError):
            WaiverScope(
                resource_type="connector",
                resource_id="sfdc-v2",
                action="execute",
                classification="top-secret",
            )


class TestCreateWaiverRequest:

    def _valid_payload(self, **overrides):
        base = {
            "scope": {
                "resource_type": "connector",
                "resource_id": "sfdc-connector-v2",
                "action": "execute",
            },
            "justification": "A" * 25,
            "expires_at": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
        }
        base.update(overrides)
        return base

    def test_should_accept_valid_minimal_request(self):
        from schemas.waivers import CreateWaiverRequest
        req = CreateWaiverRequest(**self._valid_payload())
        assert req.scope.resource_type.value == "connector"
        assert req.justification == "A" * 25

    def test_should_accept_request_with_all_optional_fields(self):
        from schemas.waivers import CreateWaiverRequest
        req = CreateWaiverRequest(**self._valid_payload(
            evidence_refs=["https://jira.example.com/RISK-1234"],
            metadata={"ticket_id": "JIRA-5678", "risk_tier": "medium"},
        ))
        assert req.evidence_refs == ["https://jira.example.com/RISK-1234"]
        assert req.metadata["ticket_id"] == "JIRA-5678"

    def test_should_reject_justification_too_short(self):
        from schemas.waivers import CreateWaiverRequest
        with pytest.raises(ValidationError, match="justification"):
            CreateWaiverRequest(**self._valid_payload(justification="Too short"))

    def test_should_reject_justification_too_long(self):
        from schemas.waivers import CreateWaiverRequest
        with pytest.raises(ValidationError, match="justification"):
            CreateWaiverRequest(**self._valid_payload(justification="A" * 5001))

    def test_should_reject_expires_at_in_the_past(self):
        from schemas.waivers import CreateWaiverRequest
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        with pytest.raises(ValidationError, match="future"):
            CreateWaiverRequest(**self._valid_payload(expires_at=past))

    def test_should_reject_expires_at_beyond_90_days(self):
        from schemas.waivers import CreateWaiverRequest
        far_future = (datetime.now(timezone.utc) + timedelta(days=91)).isoformat()
        with pytest.raises(ValidationError, match="90 days"):
            CreateWaiverRequest(**self._valid_payload(expires_at=far_future))

    def test_should_accept_z_suffix_datetime(self):
        from schemas.waivers import CreateWaiverRequest
        future = (datetime.now(timezone.utc) + timedelta(days=30))
        iso_z = future.strftime("%Y-%m-%dT%H:%M:%SZ")
        req = CreateWaiverRequest(**self._valid_payload(expires_at=iso_z))
        assert req.expires_at is not None

    def test_should_reject_metadata_over_10kb(self):
        from schemas.waivers import CreateWaiverRequest
        huge_metadata = {"data": "x" * 11000}
        with pytest.raises(ValidationError, match="10 KB"):
            CreateWaiverRequest(**self._valid_payload(metadata=huge_metadata))

    def test_should_reject_extra_fields(self):
        from schemas.waivers import CreateWaiverRequest
        with pytest.raises(ValidationError):
            CreateWaiverRequest(**self._valid_payload(unknown_field="bad"))

    def test_should_reject_missing_scope(self):
        from schemas.waivers import CreateWaiverRequest
        with pytest.raises(ValidationError):
            CreateWaiverRequest(
                justification="A" * 25,
                expires_at=(datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
            )

    def test_should_accept_all_resource_types(self):
        from schemas.waivers import CreateWaiverRequest
        for rt in ["connector", "tool", "marketplace_asset", "export"]:
            req = CreateWaiverRequest(**self._valid_payload(
                scope={"resource_type": rt, "resource_id": "test-id", "action": "execute"}
            ))
            assert req.scope.resource_type.value == rt


class TestWaiverResponse:

    def test_should_build_response_from_dict(self):
        from schemas.waivers import WaiverResponse
        now = datetime.now(timezone.utc).isoformat()
        resp = WaiverResponse(
            waiver_id="550e8400-e29b-41d4-a716-446655440000",
            tenant_id="tenant-123",
            scope={
                "resource_type": "connector",
                "resource_id": "sfdc-v2",
                "action": "execute",
            },
            justification="Business critical need for testing",
            status="requested",
            requested_by="user-abc",
            requested_at=now,
            expires_at=now,
            created_at=now,
            updated_at=now,
        )
        assert resp.waiver_id == "550e8400-e29b-41d4-a716-446655440000"
        assert resp.status.value == "requested"
        assert resp.renewal_count == 0
        assert resp.approval_chain == []


class TestWaiverErrorResponse:

    def test_should_build_error_response(self):
        from schemas.waivers import WaiverErrorResponse, WaiverErrorDetail
        err = WaiverErrorResponse(
            error=WaiverErrorDetail(
                code="INVALID_SCOPE",
                message="resource_type is required",
                details=[],
                trace_id="abc-123",
            )
        )
        assert err.error.code == "INVALID_SCOPE"


class TestApproveWaiverRequest:

    def test_should_accept_valid_approve_request(self):
        from schemas.waivers import ApproveWaiverRequest
        req = ApproveWaiverRequest(
            evidence_refs=["https://jira.example.com/RISK-1234"],
            notes="Reviewed and accepted",
        )
        assert len(req.evidence_refs) == 1
        assert req.notes == "Reviewed and accepted"

    def test_should_accept_without_notes(self):
        from schemas.waivers import ApproveWaiverRequest
        req = ApproveWaiverRequest(
            evidence_refs=["https://jira.example.com/RISK-1234"],
        )
        assert req.notes is None

    def test_should_reject_empty_evidence_refs(self):
        from schemas.waivers import ApproveWaiverRequest
        with pytest.raises(ValidationError):
            ApproveWaiverRequest(evidence_refs=[])

    def test_should_reject_missing_evidence_refs(self):
        from schemas.waivers import ApproveWaiverRequest
        with pytest.raises(ValidationError):
            ApproveWaiverRequest()

    def test_should_reject_blank_evidence_ref(self):
        from schemas.waivers import ApproveWaiverRequest
        with pytest.raises(ValidationError, match="blank"):
            ApproveWaiverRequest(evidence_refs=["   "])

    def test_should_reject_evidence_ref_too_long(self):
        from schemas.waivers import ApproveWaiverRequest
        with pytest.raises(ValidationError, match="2048"):
            ApproveWaiverRequest(evidence_refs=["x" * 2049])

    def test_should_reject_extra_fields(self):
        from schemas.waivers import ApproveWaiverRequest
        with pytest.raises(ValidationError):
            ApproveWaiverRequest(evidence_refs=["https://x.com"], unknown_field="bad")


class TestRejectWaiverRequest:

    def test_should_accept_valid_reject_request(self):
        from schemas.waivers import RejectWaiverRequest
        req = RejectWaiverRequest(
            reason="Risk assessment indicates unacceptable exposure for this connector.",
            notes="Please resubmit after patch",
        )
        assert "unacceptable" in req.reason
        assert req.notes == "Please resubmit after patch"

    def test_should_accept_without_notes(self):
        from schemas.waivers import RejectWaiverRequest
        req = RejectWaiverRequest(
            reason="Insufficient justification provided in the waiver request.",
        )
        assert req.notes is None

    def test_should_reject_short_reason(self):
        from schemas.waivers import RejectWaiverRequest
        with pytest.raises(ValidationError):
            RejectWaiverRequest(reason="Too short")

    def test_should_reject_missing_reason(self):
        from schemas.waivers import RejectWaiverRequest
        with pytest.raises(ValidationError):
            RejectWaiverRequest()

    def test_should_reject_extra_fields(self):
        from schemas.waivers import RejectWaiverRequest
        with pytest.raises(ValidationError):
            RejectWaiverRequest(reason="Valid reason for rejecting waiver", unknown_field="bad")
