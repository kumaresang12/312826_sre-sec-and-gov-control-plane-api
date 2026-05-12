"""
Tests for cancel_waiver in service/waiverService.py.

Covers:
  - Successful cancellation of a 'requested' waiver (no OPA interaction)
  - Successful cancellation of an 'approved' waiver (with OPA removal)
  - Caller is not the original requester → WaiverCancelForbiddenError (403)
  - Waiver not found → WaiverNotFoundError (404)
  - Invalid waiver_id format (bad UUID) → WaiverServiceError (400)
  - Invalid status transition (waiver in 'rejected'/'cancelled' state) → WaiverInvalidStatusError (409)
  - DB update failure → WaiverServiceError (500)
  - OPA removal failure (non-blocking — cancellation still persisted)
  - Audit emission failure (non-blocking — cancellation still persisted)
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


def _make_token(sub="requester-uuid-abc", username="admin-user",
                issuer="http://localhost:8080/realms/tenant-123", azp="my-client"):
    """Build a mock JWT payload."""
    return {
        "sub": sub,
        "preferred_username": username,
        "iss": issuer,
        "azp": azp,
        "resource_access": {azp: {"roles": ["tenant-admin"]}},
        "realm_access": {"roles": ["tenant-admin"]},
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


WAIVER_ID = "550e8400-e29b-41d4-a716-446655440000"


# ---------------------------------------------------------------------------
# 1. Successful cancellation of a 'requested' waiver (no OPA call)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_requested_success():
    """Cancel a waiver in 'requested' status — no OPA interaction expected."""
    from service.waiverService import cancel_waiver

    db = AsyncMock()
    db.find = AsyncMock(return_value=[_waiver_row(status="requested")])
    db.update = AsyncMock()

    token = _make_token()

    with patch("service.waiverService.emit_waiver_cancelled") as mock_emit, \
         patch.object(asyncio, "to_thread", new_callable=AsyncMock) as mock_to_thread:
        result = await cancel_waiver(
            db=db,
            token_payload=token,
            waiver_id=WAIVER_ID,
            trace_id="trace-1",
            request_id="req-1",
        )

    assert result["status"] == "cancelled"
    assert result["waiver_id"] == WAIVER_ID
    db.update.assert_called_once()
    update_kwargs = db.update.call_args
    assert update_kwargs.kwargs["updates"]["status"] == "cancelled"
    assert "cancelled_at" in update_kwargs.kwargs["updates"]
    assert "updated_at" in update_kwargs.kwargs["updates"]

    # No OPA call for 'requested' waivers
    mock_to_thread.assert_not_called()

    # Audit event emitted
    mock_emit.assert_called_once()
    emit_kwargs = mock_emit.call_args.kwargs
    assert emit_kwargs["waiver_id"] == WAIVER_ID
    assert emit_kwargs["previous_status"] == "requested"


# ---------------------------------------------------------------------------
# 2. Successful cancellation of an 'approved' waiver (with OPA removal)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_approved_success_with_opa_removal():
    """Cancel a waiver in 'approved' status — OPA removal should be triggered."""
    from service.waiverService import cancel_waiver

    row = _waiver_row(status="approved")
    row["approved_by"] = "approver-xyz"
    row["approved_at"] = datetime(2026, 4, 16, 10, 0, 0, tzinfo=timezone.utc)

    db = AsyncMock()
    db.find = AsyncMock(return_value=[row])
    db.update = AsyncMock()

    token = _make_token()

    with patch("service.waiverService.emit_waiver_cancelled") as mock_emit, \
         patch("service.waiverService.PolicyManagerService") as mock_policy_cls, \
         patch.object(asyncio, "to_thread", new_callable=AsyncMock) as mock_to_thread:
        result = await cancel_waiver(
            db=db,
            token_payload=token,
            waiver_id=WAIVER_ID,
            trace_id="trace-2",
            request_id="req-2",
        )

    assert result["status"] == "cancelled"
    db.update.assert_called_once()

    # OPA removal should have been called
    mock_to_thread.assert_called_once()
    call_args = mock_to_thread.call_args
    # The first positional arg is the method reference
    assert call_args.kwargs["tenant"] == "tenant-123"
    assert call_args.kwargs["waiver_type"] == "connector"
    assert call_args.kwargs["resource_id"] == "sfdc-connector-v2"
    assert call_args.kwargs["waiver_id"] == WAIVER_ID

    # Audit event emitted with previous_status='approved'
    mock_emit.assert_called_once()
    assert mock_emit.call_args.kwargs["previous_status"] == "approved"


# ---------------------------------------------------------------------------
# 3. Caller is not the original requester → 403
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_not_requester():
    """Cancel attempt by a different user should raise WaiverCancelForbiddenError."""
    from service.waiverService import cancel_waiver, WaiverCancelForbiddenError

    db = AsyncMock()
    db.find = AsyncMock(return_value=[_waiver_row(requested_by="original-user-999")])

    token = _make_token(sub="different-user-123")

    with pytest.raises(WaiverCancelForbiddenError):
        await cancel_waiver(db=db, token_payload=token, waiver_id=WAIVER_ID)


# ---------------------------------------------------------------------------
# 4. Waiver not found → 404
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_not_found():
    """Cancel a non-existent waiver should raise WaiverNotFoundError."""
    from service.waiverService import cancel_waiver, WaiverNotFoundError

    db = AsyncMock()
    db.find = AsyncMock(return_value=[])

    token = _make_token()

    with pytest.raises(WaiverNotFoundError):
        await cancel_waiver(db=db, token_payload=token, waiver_id=WAIVER_ID)


# ---------------------------------------------------------------------------
# 5. Invalid waiver_id format (bad UUID) → 400
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_invalid_uuid():
    """Cancel with an invalid UUID should raise WaiverServiceError."""
    from service.waiverService import cancel_waiver, WaiverServiceError

    db = AsyncMock()
    token = _make_token()

    with pytest.raises(WaiverServiceError, match="Invalid waiver_id format"):
        await cancel_waiver(db=db, token_payload=token, waiver_id="not-a-uuid")


# ---------------------------------------------------------------------------
# 6. Invalid status transition — waiver already rejected
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_already_rejected():
    """Cancel a 'rejected' waiver should raise WaiverInvalidStatusError."""
    from service.waiverService import cancel_waiver, WaiverInvalidStatusError

    db = AsyncMock()
    db.find = AsyncMock(return_value=[_waiver_row(status="rejected")])

    token = _make_token()

    with pytest.raises(WaiverInvalidStatusError):
        await cancel_waiver(db=db, token_payload=token, waiver_id=WAIVER_ID)


# ---------------------------------------------------------------------------
# 7. Invalid status transition — waiver already cancelled
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_already_cancelled():
    """Cancel a 'cancelled' waiver should raise WaiverInvalidStatusError."""
    from service.waiverService import cancel_waiver, WaiverInvalidStatusError

    db = AsyncMock()
    db.find = AsyncMock(return_value=[_waiver_row(status="cancelled")])

    token = _make_token()

    with pytest.raises(WaiverInvalidStatusError):
        await cancel_waiver(db=db, token_payload=token, waiver_id=WAIVER_ID)


# ---------------------------------------------------------------------------
# 8. Invalid status transition — waiver expired
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_expired():
    """Cancel an 'expired' waiver should raise WaiverInvalidStatusError."""
    from service.waiverService import cancel_waiver, WaiverInvalidStatusError

    db = AsyncMock()
    db.find = AsyncMock(return_value=[_waiver_row(status="expired")])

    token = _make_token()

    with pytest.raises(WaiverInvalidStatusError):
        await cancel_waiver(db=db, token_payload=token, waiver_id=WAIVER_ID)


# ---------------------------------------------------------------------------
# 9. DB update failure → 500
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_db_update_failure():
    """DB update failure should raise WaiverServiceError."""
    from service.waiverService import cancel_waiver, WaiverServiceError
    from service.databaseService import DatabaseServiceError

    db = AsyncMock()
    db.find = AsyncMock(return_value=[_waiver_row(status="requested")])
    db.update = AsyncMock(side_effect=DatabaseServiceError("Connection lost"))

    token = _make_token()

    with pytest.raises(WaiverServiceError, match="Failed to cancel waiver"):
        await cancel_waiver(db=db, token_payload=token, waiver_id=WAIVER_ID)


# ---------------------------------------------------------------------------
# 10. DB find failure → 500
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_db_find_failure():
    """DB find failure should raise WaiverServiceError."""
    from service.waiverService import cancel_waiver, WaiverServiceError
    from service.databaseService import DatabaseServiceError

    db = AsyncMock()
    db.find = AsyncMock(side_effect=DatabaseServiceError("Connection lost"))

    token = _make_token()

    with pytest.raises(WaiverServiceError, match="Failed to fetch waiver"):
        await cancel_waiver(db=db, token_payload=token, waiver_id=WAIVER_ID)


# ---------------------------------------------------------------------------
# 11. OPA removal failure is non-blocking
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_opa_removal_failure_non_blocking():
    """OPA removal failure should NOT prevent cancellation."""
    from service.waiverService import cancel_waiver
    from service.policyManagerService import PolicyManagerServiceError

    row = _waiver_row(status="approved")
    row["approved_by"] = "approver-xyz"
    row["approved_at"] = datetime(2026, 4, 16, 10, 0, 0, tzinfo=timezone.utc)

    db = AsyncMock()
    db.find = AsyncMock(return_value=[row])
    db.update = AsyncMock()

    token = _make_token()

    with patch("service.waiverService.emit_waiver_cancelled") as mock_emit, \
         patch("service.waiverService.PolicyManagerService"), \
         patch.object(asyncio, "to_thread", new_callable=AsyncMock,
                      side_effect=PolicyManagerServiceError("OPA down")):
        result = await cancel_waiver(
            db=db, token_payload=token, waiver_id=WAIVER_ID,
        )

    # Cancellation should succeed despite OPA failure
    assert result["status"] == "cancelled"
    db.update.assert_called_once()
    mock_emit.assert_called_once()


# ---------------------------------------------------------------------------
# 12. Audit emission failure is non-blocking
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_audit_failure_non_blocking():
    """Audit emission failure should NOT prevent cancellation."""
    from service.waiverService import cancel_waiver

    db = AsyncMock()
    db.find = AsyncMock(return_value=[_waiver_row(status="requested")])
    db.update = AsyncMock()

    token = _make_token()

    with patch("service.waiverService.emit_waiver_cancelled",
               side_effect=Exception("Kafka down")):
        result = await cancel_waiver(
            db=db, token_payload=token, waiver_id=WAIVER_ID,
        )

    # Cancellation should succeed despite audit failure
    assert result["status"] == "cancelled"
    db.update.assert_called_once()


# ---------------------------------------------------------------------------
# 13. Missing JWT sub → 401
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_missing_sub():
    """Token without sub should raise WaiverServiceError."""
    from service.waiverService import cancel_waiver, WaiverServiceError

    db = AsyncMock()
    token = {"iss": "http://localhost:8080/realms/tenant-123"}

    with pytest.raises(WaiverServiceError, match="Cannot determine user"):
        await cancel_waiver(db=db, token_payload=token, waiver_id=WAIVER_ID)


# ---------------------------------------------------------------------------
# 14. Missing issuer → 401
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_missing_issuer():
    """Token without iss should raise WaiverServiceError."""
    from service.waiverService import cancel_waiver, WaiverServiceError

    db = AsyncMock()
    token = {"sub": "user-123", "preferred_username": "user"}

    with pytest.raises(WaiverServiceError, match="Cannot determine tenant"):
        await cancel_waiver(db=db, token_payload=token, waiver_id=WAIVER_ID)


# ---------------------------------------------------------------------------
# 15. Cancel approved waiver — verify response shape
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_response_shape():
    """Verify the response contains all expected fields."""
    from service.waiverService import cancel_waiver

    db = AsyncMock()
    db.find = AsyncMock(return_value=[_waiver_row(status="requested")])
    db.update = AsyncMock()

    token = _make_token()

    with patch("service.waiverService.emit_waiver_cancelled"):
        result = await cancel_waiver(
            db=db, token_payload=token, waiver_id=WAIVER_ID,
        )

    assert "waiver_id" in result
    assert "tenant_id" in result
    assert "scope" in result
    assert "status" in result
    assert "requested_by" in result
    assert "requested_at" in result
    assert "expires_at" in result
    assert "created_at" in result
    assert "updated_at" in result
    assert result["scope"]["resource_type"] == "connector"
    assert result["scope"]["resource_id"] == "sfdc-connector-v2"


# ---------------------------------------------------------------------------
# 16. Cancel waiver — scope without optional fields
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_waiver_scope_without_optional_fields():
    """Cancel waiver with scope missing classification/region."""
    from service.waiverService import cancel_waiver

    row = _waiver_row(status="requested")
    row["scope_classification"] = None
    row["scope_region"] = None

    db = AsyncMock()
    db.find = AsyncMock(return_value=[row])
    db.update = AsyncMock()

    token = _make_token()

    with patch("service.waiverService.emit_waiver_cancelled") as mock_emit:
        result = await cancel_waiver(
            db=db, token_payload=token, waiver_id=WAIVER_ID,
        )

    assert result["status"] == "cancelled"
    scope_in_event = mock_emit.call_args.kwargs["scope"]
    assert "classification" not in scope_in_event
    assert "region" not in scope_in_event
