"""
Tests for approve_waiver and reject_waiver in service/waiverService.py.

Covers:
  - Successful approval with DB update, OPA sync, audit event
  - Self-approval blocked (requester == approver)
  - Waiver not found (404)
  - Invalid waiver_id format (bad UUID)
  - Invalid status transition (waiver not in 'requested' state)
  - DB update failures
  - OPA sync failure (non-blocking)
  - Audit emission failure (non-blocking)
  - Successful rejection with DB update, audit event
  - Rejection with notes
  - Rejection of already-rejected waiver (409)
"""
import asyncio
import sys
import pytest

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch


@pytest.fixture(autouse=True)
def _mock_waiver_service_dependencies(monkeypatch):
    """Mock DB/config dependencies to avoid real imports and import-time side effects."""
    mock_adapter_module = MagicMock()
    mock_adapter_module.AdapterError = type("AdapterError", (Exception,), {})
    mock_adapter_module.DatabaseAdapter = MagicMock()
    monkeypatch.setitem(sys.modules, "data.databaseAdapter", mock_adapter_module)
    monkeypatch.setitem(sys.modules, "data.databases.postgres.postgresAdapter", MagicMock())

    database_service_error = type("DatabaseServiceError", (Exception,), {})
    mock_db_svc = MagicMock()
    mock_db_svc.DatabaseService = MagicMock
    mock_db_svc.DatabaseServiceError = database_service_error
    monkeypatch.setitem(sys.modules, "service.databaseService", mock_db_svc)

    mock_config = MagicMock()
    mock_config.get_config = lambda: {
        "postgres": {"tables": {"waivers": "waivers", "evidence_packs": "evidence_packs"}}
    }
    monkeypatch.setitem(sys.modules, "app.config", mock_config)

    # Ensure fresh import
    monkeypatch.delitem(sys.modules, "service.waiverService", raising=False)


def _make_token(sub="approver-uuid-xyz", username="security-admin-user",
                issuer="http://localhost:8080/realms/tenant-123", azp="my-client"):
    """Build a mock JWT payload."""
    return {
        "sub": sub,
        "preferred_username": username,
        "iss": issuer,
        "azp": azp,
        "resource_access": {azp: {"roles": ["security-admin"]}},
        "realm_access": {"roles": ["security-admin"]},
    }


def _waiver_row(waiver_id="550e8400-e29b-41d4-a716-446655440000",
                requested_by="requester-uuid-abc", status="requested"):
    """Build a mock waiver DB row."""
    return {
        "waiver_id": waiver_id,
        "tenant_id": "tenant-123",
        "scope_resource_type": "connector",
        "scope_resource_id": "sfdc-connector-v2",
        "scope_action": "execute",
        "scope_classification": "restricted",
        "scope_region": "us-west-2",
        "justification": "Business critical connector needed",
        "status": status,
        "requested_by": requested_by,
        "requested_at": datetime(2026, 4, 15, 10, 30, 0, tzinfo=timezone.utc),
        "expires_at": datetime(2026, 7, 1, 0, 0, 0, tzinfo=timezone.utc),
        "evidence_refs": ["https://jira.example.com/RISK-1234"],
        "parent_waiver_id": None,
        "renewal_count": 0,
        "metadata": None,
        "created_at": datetime(2026, 4, 15, 10, 30, 0, tzinfo=timezone.utc),
        "updated_at": datetime(2026, 4, 15, 10, 30, 0, tzinfo=timezone.utc),
    }


# ---------------------------------------------------------------------------
# approve_waiver tests
# ---------------------------------------------------------------------------

class TestApproveWaiver:

    @pytest.mark.asyncio
    async def test_should_approve_waiver_successfully(self):
        from service.waiverService import approve_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row()])
        mock_db.update = AsyncMock(return_value=1)
        token = _make_token()

        with patch("service.waiverService.emit_waiver_approved") as mock_emit, \
             patch("service.waiverService.PolicyManagerService") as mock_pms, \
             patch.object(asyncio, "to_thread", new_callable=AsyncMock) as mock_thread:
            mock_pms_instance = MagicMock()
            mock_pms.return_value = mock_pms_instance
            result = await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
                notes="Approved after review",
                trace_id="trace-1",
                request_id="req-1",
            )

        assert result["status"] == "approved"
        assert result["approval_chain"][0]["approver_id"] == "approver-uuid-xyz"
        assert result["approval_chain"][0]["notes"] == "Approved after review"
        assert len(result["approval_chain"][0]["evidence_refs"]) == 1
        mock_db.update.assert_called_once()
        # Verify approval_notes and approval_evidence_refs are stored in DB
        update_kwargs = mock_db.update.call_args[1]
        assert update_kwargs["updates"]["approval_notes"] == "Approved after review"
        assert update_kwargs["updates"]["approval_evidence_refs"] == ["https://jira.example.com/RISK-1234"]
        mock_emit.assert_called_once()
        mock_thread.assert_called_once()

    @pytest.mark.asyncio
    async def test_should_block_self_approval(self):
        from service.waiverService import approve_waiver, WaiverSelfApprovalError
        mock_db = AsyncMock()
        # requested_by matches the approver's sub
        mock_db.find = AsyncMock(return_value=[_waiver_row(requested_by="approver-uuid-xyz")])
        token = _make_token(sub="approver-uuid-xyz")

        with pytest.raises(WaiverSelfApprovalError, match="Self-approval"):
            await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )

    @pytest.mark.asyncio
    async def test_should_raise_not_found(self):
        from service.waiverService import approve_waiver, WaiverNotFoundError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        token = _make_token()

        with pytest.raises(WaiverNotFoundError):
            await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )

    @pytest.mark.asyncio
    async def test_should_raise_invalid_status(self):
        from service.waiverService import approve_waiver, WaiverInvalidStatusError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row(status="approved")])
        token = _make_token()

        with pytest.raises(WaiverInvalidStatusError, match="approved"):
            await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )

    @pytest.mark.asyncio
    async def test_should_raise_on_invalid_uuid(self):
        from service.waiverService import approve_waiver, WaiverServiceError
        mock_db = AsyncMock()
        token = _make_token()

        with pytest.raises(WaiverServiceError, match="Invalid waiver_id"):
            await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="not-a-uuid",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )

    @pytest.mark.asyncio
    async def test_should_handle_db_update_failure(self):
        from service.waiverService import approve_waiver, WaiverServiceError
        from service.databaseService import DatabaseServiceError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row()])
        mock_db.update = AsyncMock(side_effect=DatabaseServiceError("update failed"))
        token = _make_token()

        with pytest.raises(WaiverServiceError, match="Failed to approve waiver"):
            await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )

    @pytest.mark.asyncio
    async def test_should_succeed_even_if_opa_sync_fails(self):
        from service.waiverService import approve_waiver
        from service.policyManagerService import PolicyManagerServiceError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row()])
        mock_db.update = AsyncMock(return_value=1)
        token = _make_token()

        with patch("service.waiverService.emit_waiver_approved"), \
             patch("service.waiverService.PolicyManagerService") as mock_pms, \
             patch.object(asyncio, "to_thread", new_callable=AsyncMock) as mock_thread:
            mock_pms.return_value = MagicMock()
            mock_thread.side_effect = PolicyManagerServiceError("OPA down")

            result = await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )
        assert result["status"] == "approved"

    @pytest.mark.asyncio
    async def test_should_succeed_even_if_audit_emission_fails(self):
        from service.waiverService import approve_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row()])
        mock_db.update = AsyncMock(return_value=1)
        token = _make_token()

        with patch("service.waiverService.emit_waiver_approved", side_effect=Exception("kafka down")), \
             patch("service.waiverService.PolicyManagerService") as mock_pms, \
             patch.object(asyncio, "to_thread", new_callable=AsyncMock):
            mock_pms.return_value = MagicMock()
            result = await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )
        assert result["status"] == "approved"

    @pytest.mark.asyncio
    async def test_should_raise_unauthorized_missing_issuer(self):
        from service.waiverService import approve_waiver, WaiverServiceError
        mock_db = AsyncMock()
        token = {"sub": "user-1", "preferred_username": "user-1", "iss": ""}

        with pytest.raises(WaiverServiceError, match="Cannot determine tenant"):
            await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )

    @pytest.mark.asyncio
    async def test_should_raise_unauthorized_missing_user(self):
        from service.waiverService import approve_waiver, WaiverServiceError
        mock_db = AsyncMock()
        token = {"iss": "http://localhost:8080/realms/tenant-123"}

        with pytest.raises(WaiverServiceError, match="Cannot determine user"):
            await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )

    @pytest.mark.asyncio
    async def test_should_handle_db_find_failure(self):
        from service.waiverService import approve_waiver, WaiverServiceError
        from service.databaseService import DatabaseServiceError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(side_effect=DatabaseServiceError("connection lost"))
        token = _make_token()

        with pytest.raises(WaiverServiceError, match="Failed to fetch waiver"):
            await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )

    @pytest.mark.asyncio
    async def test_approval_response_has_correct_scope(self):
        from service.waiverService import approve_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row()])
        mock_db.update = AsyncMock(return_value=1)
        token = _make_token()

        with patch("service.waiverService.emit_waiver_approved"), \
             patch("service.waiverService.PolicyManagerService") as mock_pms, \
             patch.object(asyncio, "to_thread", new_callable=AsyncMock):
            mock_pms.return_value = MagicMock()
            result = await approve_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                evidence_refs=["https://jira.example.com/RISK-1234"],
            )

        assert result["scope"]["resource_type"] == "connector"
        assert result["scope"]["resource_id"] == "sfdc-connector-v2"
        assert result["scope"]["action"] == "execute"
        assert result["scope"]["classification"] == "restricted"
        assert result["scope"]["region"] == "us-west-2"


# ---------------------------------------------------------------------------
# reject_waiver tests
# ---------------------------------------------------------------------------

class TestRejectWaiver:

    @pytest.mark.asyncio
    async def test_should_reject_waiver_successfully(self):
        from service.waiverService import reject_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row()])
        mock_db.update = AsyncMock(return_value=1)
        token = _make_token()

        with patch("service.waiverService.emit_waiver_rejected") as mock_emit:
            result = await reject_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                reason="Risk too high — unacceptable exposure",
                notes="Please resubmit after patching",
                trace_id="trace-2",
                request_id="req-2",
            )

        assert result["status"] == "rejected"
        mock_db.update.assert_called_once()
        update_kwargs = mock_db.update.call_args[1]
        assert update_kwargs["updates"]["rejection_reason"] == "Risk too high — unacceptable exposure"
        assert update_kwargs["updates"]["rejected_by"] == "approver-uuid-xyz"
        mock_emit.assert_called_once()

    @pytest.mark.asyncio
    async def test_should_raise_not_found(self):
        from service.waiverService import reject_waiver, WaiverNotFoundError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        token = _make_token()

        with pytest.raises(WaiverNotFoundError):
            await reject_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                reason="Not found test reason for rejection",
            )

    @pytest.mark.asyncio
    async def test_should_raise_invalid_status(self):
        from service.waiverService import reject_waiver, WaiverInvalidStatusError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row(status="rejected")])
        token = _make_token()

        with pytest.raises(WaiverInvalidStatusError, match="rejected"):
            await reject_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                reason="Already rejected waiver test reason",
            )

    @pytest.mark.asyncio
    async def test_should_raise_on_invalid_uuid(self):
        from service.waiverService import reject_waiver, WaiverServiceError
        mock_db = AsyncMock()
        token = _make_token()

        with pytest.raises(WaiverServiceError, match="Invalid waiver_id"):
            await reject_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="bad-uuid",
                reason="Invalid UUID test reason for reject",
            )

    @pytest.mark.asyncio
    async def test_should_handle_db_update_failure(self):
        from service.waiverService import reject_waiver, WaiverServiceError
        from service.databaseService import DatabaseServiceError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row()])
        mock_db.update = AsyncMock(side_effect=DatabaseServiceError("update failed"))
        token = _make_token()

        with pytest.raises(WaiverServiceError, match="Failed to reject waiver"):
            await reject_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                reason="DB failure test reason for rejection",
            )

    @pytest.mark.asyncio
    async def test_should_succeed_even_if_audit_emission_fails(self):
        from service.waiverService import reject_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row()])
        mock_db.update = AsyncMock(return_value=1)
        token = _make_token()

        with patch("service.waiverService.emit_waiver_rejected", side_effect=Exception("kafka down")):
            result = await reject_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                reason="Kafka failure resilience test reason",
            )
        assert result["status"] == "rejected"

    @pytest.mark.asyncio
    async def test_reject_does_not_sync_to_opa(self):
        """Rejection should NOT call PolicyManagerService."""
        from service.waiverService import reject_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row()])
        mock_db.update = AsyncMock(return_value=1)
        token = _make_token()

        with patch("service.waiverService.emit_waiver_rejected"), \
             patch("service.waiverService.PolicyManagerService") as mock_pms:
            await reject_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                reason="No OPA sync should happen for rejections",
            )
            mock_pms.assert_not_called()

    @pytest.mark.asyncio
    async def test_reject_response_has_correct_scope(self):
        from service.waiverService import reject_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_waiver_row()])
        mock_db.update = AsyncMock(return_value=1)
        token = _make_token()

        with patch("service.waiverService.emit_waiver_rejected"):
            result = await reject_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id="550e8400-e29b-41d4-a716-446655440000",
                reason="Test rejection reason to verify scope in response",
            )

        assert result["scope"]["resource_type"] == "connector"
        assert result["scope"]["classification"] == "restricted"
        assert result["scope"]["region"] == "us-west-2"


# ---------------------------------------------------------------------------
# Error subclass tests for new exceptions
# ---------------------------------------------------------------------------

class TestNewErrorSubclasses:

    def test_waiver_self_approval_error(self):
        from service.waiverService import WaiverSelfApprovalError
        err = WaiverSelfApprovalError()
        assert err.code == "SELF_APPROVAL"
        assert "Self-approval" in str(err)

    def test_waiver_invalid_status_error(self):
        from service.waiverService import WaiverInvalidStatusError
        err = WaiverInvalidStatusError("waiver-1", "approved", "requested")
        assert err.code == "INVALID_STATUS"
        assert "approved" in str(err)
        assert "requested" in str(err)

    def test_waiver_not_found_error(self):
        from service.waiverService import WaiverNotFoundError
        err = WaiverNotFoundError("waiver-xyz")
        assert err.code == "WAIVER_NOT_FOUND"
        assert "waiver-xyz" in str(err)
