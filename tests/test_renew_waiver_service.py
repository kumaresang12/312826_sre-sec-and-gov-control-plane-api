"""
Unit tests for renew_waiver in service/waiverService.py.

Covers:
  - Successful renewal — new waiver row inserted, parent unchanged
  - renewal_count incremented from parent (0→1, 1→2)
  - Scope fields copied from original waiver
  - Original waiver is NOT in 'approved' status → WaiverInvalidStatusError (409)
  - Original waiver not found → WaiverNotFoundError (404)
  - Invalid waiver_id format (bad UUID) → WaiverServiceError (400)
  - Renewal window — current time before window opens (> 30 days before expiry) → WaiverRenewalWindowError
  - Renewal window — current time after window closes (> 30 days after expiry) → WaiverRenewalWindowError
  - Renewal window — exactly at window boundary (30 days before) → allowed
  - Renewal window — expires_at has no timezone (naive datetime) — handled correctly
  - DB insert failure → WaiverServiceError (500)
  - Audit emission failure is non-blocking (renewal still succeeds)
  - Response contains correct parent_waiver_id and status='requested'
  - Evidence refs forwarded to new waiver
  - Evidence refs default to empty list when None
  - Tenant isolation — waiver belonging to different tenant not found
  - Missing 'iss' claim in token → WaiverServiceError (UNAUTHORIZED)
  - Missing 'sub' claim in token → WaiverServiceError (UNAUTHORIZED)
"""
import sys
import uuid
import pytest

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch


# ---------------------------------------------------------------------------
# Module-level mock fixtures — applied to every test in this file
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _mock_dependencies(monkeypatch):
    """Patch all import-time side-effecting modules before waiverService is loaded."""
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

    # Force fresh import so patches take effect
    monkeypatch.delitem(sys.modules, "service.waiverService", raising=False)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_WAIVER_ID = "550e8400-e29b-41d4-a716-446655440000"
_TENANT_ID = "tenant-123"
_REQUESTER_ID = "requester-uuid-abc"


def _make_token(
    sub: str = _REQUESTER_ID,
    username: str = "admin-user",
    issuer: str = f"http://localhost:8080/realms/{_TENANT_ID}",
    azp: str = "sec-gov-control-plane-backend-core",
) -> dict:
    """Build a minimal JWT payload representing a tenant-admin caller."""
    return {
        "sub": sub,
        "preferred_username": username,
        "iss": issuer,
        "azp": azp,
        "resource_access": {azp: {"roles": ["tenant-admin"]}},
        "realm_access": {"roles": ["tenant-admin"]},
    }


def _approved_waiver_row(
    waiver_id: str = _WAIVER_ID,
    expires_at: datetime | None = None,
    renewal_count: int = 0,
    status: str = "approved",
) -> dict:
    """Build a mock approved waiver DB row within the renewal window by default."""
    # Default: expires 15 days from now — inside the ±30-day window
    if expires_at is None:
        expires_at = datetime.now(timezone.utc) + timedelta(days=15)
    return {
        "waiver_id": waiver_id,
        "tenant_id": _TENANT_ID,
        "scope_resource_type": "connector",
        "scope_resource_id": "sfdc-connector-v2",
        "scope_action": "execute",
        "scope_classification": "restricted",
        "scope_region": "us-west-2",
        "justification": "Original justification",
        "status": status,
        "requested_by": _REQUESTER_ID,
        "requested_at": datetime(2026, 4, 15, 10, 0, 0, tzinfo=timezone.utc),
        "expires_at": expires_at,
        "evidence_refs": ["https://jira.example.com/RISK-001"],
        "parent_waiver_id": None,
        "renewal_count": renewal_count,
        "metadata": None,
        "created_at": datetime(2026, 4, 15, 10, 0, 0, tzinfo=timezone.utc),
        "updated_at": datetime(2026, 4, 15, 10, 0, 0, tzinfo=timezone.utc),
    }


def _new_expires_at() -> datetime:
    """Return a valid new expiry: 30 days from now (within 90-day limit)."""
    return datetime.now(timezone.utc) + timedelta(days=30)


# ---------------------------------------------------------------------------
# TestRenewWaiverSuccess — happy-path scenarios
# ---------------------------------------------------------------------------

class TestRenewWaiverSuccess:

    @pytest.mark.asyncio
    async def test_should_insert_new_waiver_row_on_success(self):
        """A new row is inserted into the waivers table on successful renewal."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Renewal needed for Q4 delivery programme integration.",
                expires_at=_new_expires_at(),
                evidence_refs=["https://jira.example.com/RISK-RENEW-001"],
            )

        mock_db.insert.assert_called_once()
        assert result["status"] == "requested"

    @pytest.mark.asyncio
    async def test_should_return_new_waiver_id_not_original(self):
        """Response contains a brand-new waiver_id, not the original."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Continuing connector access for ongoing programme.",
                expires_at=_new_expires_at(),
            )

        assert result["waiver_id"] != _WAIVER_ID
        # Must be a valid UUID
        uuid.UUID(result["waiver_id"])

    @pytest.mark.asyncio
    async def test_should_link_parent_waiver_id_in_response(self):
        """Response must contain parent_waiver_id equal to the original waiver ID."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Continuing connector integration for delivery team.",
                expires_at=_new_expires_at(),
            )

        assert result["parent_waiver_id"] == _WAIVER_ID

    @pytest.mark.asyncio
    async def test_should_increment_renewal_count_from_zero(self):
        """First renewal: renewal_count goes from 0 to 1."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(renewal_count=0)])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="First renewal for continuing connector access.",
                expires_at=_new_expires_at(),
            )

        assert result["renewal_count"] == 1

    @pytest.mark.asyncio
    async def test_should_increment_renewal_count_from_existing(self):
        """Second renewal: renewal_count goes from 1 to 2."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(renewal_count=1)])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Second renewal for continuing connector access.",
                expires_at=_new_expires_at(),
            )

        assert result["renewal_count"] == 2

    @pytest.mark.asyncio
    async def test_should_copy_scope_fields_from_original(self):
        """New waiver inherits scope (resource_type, resource_id, action, classification, region) from the original."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Scope must be inherited from parent waiver.",
                expires_at=_new_expires_at(),
            )

        assert result["scope"]["resource_type"] == "connector"
        assert result["scope"]["resource_id"] == "sfdc-connector-v2"
        assert result["scope"]["action"] == "execute"
        assert result["scope"]["classification"] == "restricted"
        assert result["scope"]["region"] == "us-west-2"

    @pytest.mark.asyncio
    async def test_should_copy_optional_scope_fields_model_id_and_usage_type(self):
        """New waiver inherits optional scope fields (model_id, usage_type) from the original."""
        from service.waiverService import renew_waiver

        parent_row = _approved_waiver_row()
        parent_row["scope_model_id"] = "gpt-4o"
        parent_row["scope_usage_type"] = "inference"

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[parent_row])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Model access must carry over full scope on renewal.",
                expires_at=_new_expires_at(),
            )

        assert result["scope"]["model_id"] == "gpt-4o"
        assert result["scope"]["usage_type"] == "inference"

    @pytest.mark.asyncio
    async def test_should_use_new_justification_not_original(self):
        """New waiver uses the provided justification, not the parent's."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        new_justification = "Q4 programme requires continued Salesforce CRM connector access."
        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification=new_justification,
                expires_at=_new_expires_at(),
            )

        assert result["justification"] == new_justification

    @pytest.mark.asyncio
    async def test_should_forward_evidence_refs_to_new_waiver(self):
        """Evidence refs from the renewal request appear in the response."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        evidence = ["https://jira.example.com/RISK-RENEW-001", "https://confluence.example.com/q4-plan"]
        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Renewal with multiple evidence references provided.",
                expires_at=_new_expires_at(),
                evidence_refs=evidence,
            )

        assert result["evidence_refs"] == evidence

    @pytest.mark.asyncio
    async def test_should_default_evidence_refs_to_empty_list_when_none(self):
        """When evidence_refs is not provided, response contains an empty list."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Renewal with no evidence references needed here.",
                expires_at=_new_expires_at(),
                evidence_refs=None,
            )

        assert result["evidence_refs"] == []

    @pytest.mark.asyncio
    async def test_should_set_status_to_requested_on_new_waiver(self):
        """New waiver always starts with status='requested' regardless of parent."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(status="approved")])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="New renewal starts in requested state awaiting approval.",
                expires_at=_new_expires_at(),
            )

        assert result["status"] == "requested"

    @pytest.mark.asyncio
    async def test_should_return_empty_approval_chain(self):
        """New renewal waiver has an empty approval_chain — it has not been approved yet."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Approval chain should be empty for fresh renewal request.",
                expires_at=_new_expires_at(),
            )

        assert result["approval_chain"] == []

    @pytest.mark.asyncio
    async def test_should_emit_waiver_renewal_requested_audit_event(self):
        """Audit event waiver.renewal_requested is emitted on success."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested") as mock_emit:
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Audit event must be emitted for renewal traceability.",
                expires_at=_new_expires_at(),
                trace_id="trace-abc-123",
                request_id="req-xyz-456",
            )

        mock_emit.assert_called_once()
        kwargs = mock_emit.call_args.kwargs
        assert kwargs["parent_waiver_id"] == _WAIVER_ID
        assert kwargs["trace_id"] == "trace-abc-123"
        assert kwargs["request_id"] == "req-xyz-456"

    @pytest.mark.asyncio
    async def test_should_pass_correct_row_to_db_insert(self):
        """DB insert receives a row with parent_waiver_id, correct tenant, and status='requested'."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Verifying the DB row inserted contains correct fields.",
                expires_at=_new_expires_at(),
            )

        mock_db.insert.assert_called_once()
        args, kwargs = mock_db.insert.call_args
        row = kwargs.get("row", args[0] if args else None)
        assert row is not None
        assert str(row["parent_waiver_id"]) == _WAIVER_ID
        assert row["tenant_id"] == _TENANT_ID
        assert row["status"] == "requested"
        assert row["scope_resource_type"] == "connector"
        assert row["scope_resource_id"] == "sfdc-connector-v2"


# ---------------------------------------------------------------------------
# TestRenewWaiverNotFound — waiver ID not in DB or wrong tenant
# ---------------------------------------------------------------------------

class TestRenewWaiverNotFound:

    @pytest.mark.asyncio
    async def test_should_raise_not_found_when_waiver_does_not_exist(self):
        """WaiverNotFoundError raised when waiver ID is not in the database."""
        from service.waiverService import renew_waiver, WaiverNotFoundError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])  # nothing found

        with pytest.raises(WaiverNotFoundError, match=_WAIVER_ID):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="This waiver does not exist in the system.",
                expires_at=_new_expires_at(),
            )

    @pytest.mark.asyncio
    async def test_should_raise_not_found_for_different_tenant(self):
        """WaiverNotFoundError raised when waiver exists but belongs to a different tenant."""
        from service.waiverService import renew_waiver, WaiverNotFoundError

        mock_db = AsyncMock()
        # DB returns nothing because tenant filter is applied at query level
        mock_db.find = AsyncMock(return_value=[])

        token = _make_token(issuer="http://localhost:8080/realms/other-tenant")
        with pytest.raises(WaiverNotFoundError):
            await renew_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id=_WAIVER_ID,
                justification="Tenant isolation prevents accessing another tenant's waiver.",
                expires_at=_new_expires_at(),
            )


# ---------------------------------------------------------------------------
# TestRenewWaiverInvalidStatus — waiver not in 'approved' state
# ---------------------------------------------------------------------------

class TestRenewWaiverInvalidStatus:

    @pytest.mark.asyncio
    async def test_should_raise_invalid_status_when_waiver_is_requested(self):
        """WaiverInvalidStatusError raised when waiver is still in 'requested' status."""
        from service.waiverService import renew_waiver, WaiverInvalidStatusError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(status="requested")])

        with pytest.raises(WaiverInvalidStatusError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Cannot renew a waiver that has not been approved yet.",
                expires_at=_new_expires_at(),
            )

    @pytest.mark.asyncio
    async def test_should_raise_invalid_status_when_waiver_is_rejected(self):
        """WaiverInvalidStatusError raised when waiver has been rejected."""
        from service.waiverService import renew_waiver, WaiverInvalidStatusError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(status="rejected")])

        with pytest.raises(WaiverInvalidStatusError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Cannot renew a rejected waiver — must create new.",
                expires_at=_new_expires_at(),
            )

    @pytest.mark.asyncio
    async def test_should_raise_invalid_status_when_waiver_is_cancelled(self):
        """WaiverInvalidStatusError raised when waiver has been cancelled."""
        from service.waiverService import renew_waiver, WaiverInvalidStatusError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(status="cancelled")])

        with pytest.raises(WaiverInvalidStatusError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Cannot renew a cancelled waiver — must create new.",
                expires_at=_new_expires_at(),
            )

    @pytest.mark.asyncio
    async def test_should_raise_invalid_status_when_waiver_is_expired(self):
        """WaiverInvalidStatusError raised when waiver has expired."""
        from service.waiverService import renew_waiver, WaiverInvalidStatusError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(status="expired")])

        with pytest.raises(WaiverInvalidStatusError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Cannot renew an expired waiver — must create new.",
                expires_at=_new_expires_at(),
            )


# ---------------------------------------------------------------------------
# TestRenewWaiverRenewalWindow — ±30-day window enforcement
# ---------------------------------------------------------------------------

class TestRenewWaiverRenewalWindow:

    @pytest.mark.asyncio
    async def test_should_succeed_when_expiry_is_15_days_away(self):
        """Renewal allowed when original expires 15 days from now (inside window)."""
        from service.waiverService import renew_waiver

        expires_at = datetime.now(timezone.utc) + timedelta(days=15)
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(expires_at=expires_at)])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Expiry 15 days away — inside the 30-day renewal window.",
                expires_at=_new_expires_at(),
            )
        assert result["status"] == "requested"

    @pytest.mark.asyncio
    async def test_should_succeed_when_expiry_is_exactly_30_days_away(self):
        """Renewal allowed exactly at the 30-day boundary (window opens today)."""
        from service.waiverService import renew_waiver

        expires_at = datetime.now(timezone.utc) + timedelta(days=30)
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(expires_at=expires_at)])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Expiry at exactly 30 days — boundary condition, should be allowed.",
                expires_at=_new_expires_at(),
            )
        assert result["status"] == "requested"

    @pytest.mark.asyncio
    async def test_should_succeed_when_waiver_already_expired_within_30_days(self):
        """Renewal allowed when waiver expired 10 days ago (still within ±30 window)."""
        from service.waiverService import renew_waiver

        expires_at = datetime.now(timezone.utc) - timedelta(days=10)
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(expires_at=expires_at)])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Waiver expired 10 days ago — still within the grace window.",
                expires_at=_new_expires_at(),
            )
        assert result["status"] == "requested"

    @pytest.mark.asyncio
    async def test_should_raise_renewal_window_error_when_expiry_is_50_days_away(self):
        """WaiverRenewalWindowError raised when original expires 50 days from now (outside window)."""
        from service.waiverService import renew_waiver, WaiverRenewalWindowError

        expires_at = datetime.now(timezone.utc) + timedelta(days=50)
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(expires_at=expires_at)])

        with pytest.raises(WaiverRenewalWindowError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Expiry 50 days away — too early to renew, outside the window.",
                expires_at=_new_expires_at(),
            )

    @pytest.mark.asyncio
    async def test_should_raise_renewal_window_error_when_expired_40_days_ago(self):
        """WaiverRenewalWindowError raised when waiver expired 40 days ago (outside grace window)."""
        from service.waiverService import renew_waiver, WaiverRenewalWindowError

        expires_at = datetime.now(timezone.utc) - timedelta(days=40)
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(expires_at=expires_at)])

        with pytest.raises(WaiverRenewalWindowError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Waiver expired 40 days ago — past the grace window.",
                expires_at=_new_expires_at(),
            )

    @pytest.mark.asyncio
    async def test_should_handle_naive_datetime_expires_at_from_db(self):
        """Renewal succeeds when DB returns a timezone-naive datetime for expires_at."""
        from service.waiverService import renew_waiver

        # DB returns naive datetime (no tzinfo) — service must normalise to UTC
        naive_expires = datetime.utcnow() + timedelta(days=15)
        assert naive_expires.tzinfo is None

        row = _approved_waiver_row()
        row["expires_at"] = naive_expires

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[row])
        mock_db.insert = AsyncMock(return_value=None)

        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="DB returns naive datetime — service handles timezone normalisation.",
                expires_at=_new_expires_at(),
            )
        assert result["status"] == "requested"


# ---------------------------------------------------------------------------
# TestRenewWaiverInvalidId — malformed waiver_id
# ---------------------------------------------------------------------------

class TestRenewWaiverInvalidId:

    @pytest.mark.asyncio
    async def test_should_raise_service_error_for_non_uuid_waiver_id(self):
        """WaiverServiceError (INVALID_WAIVER_ID) raised when waiver_id is not a valid UUID."""
        from service.waiverService import renew_waiver, WaiverServiceError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])

        with pytest.raises(WaiverServiceError) as exc_info:
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id="not-a-valid-uuid",
                justification="Testing malformed UUID input handling.",
                expires_at=_new_expires_at(),
            )
        assert exc_info.value.code == "INVALID_WAIVER_ID"

    @pytest.mark.asyncio
    async def test_should_raise_service_error_for_empty_waiver_id(self):
        """WaiverServiceError raised when waiver_id is an empty string."""
        from service.waiverService import renew_waiver, WaiverServiceError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])

        with pytest.raises(WaiverServiceError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id="",
                justification="Empty waiver_id must be rejected before any DB call.",
                expires_at=_new_expires_at(),
            )


# ---------------------------------------------------------------------------
# TestRenewWaiverDbFailure — DB errors
# ---------------------------------------------------------------------------

class TestRenewWaiverDbFailure:

    @pytest.mark.asyncio
    async def test_should_raise_service_error_when_db_insert_fails(self):
        """WaiverServiceError raised when DB insert throws DatabaseServiceError."""
        from service.waiverService import renew_waiver, WaiverServiceError
        from service.databaseService import DatabaseServiceError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(side_effect=DatabaseServiceError("connection lost"))

        with pytest.raises(WaiverServiceError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="DB insert failure must propagate as a service error.",
                expires_at=_new_expires_at(),
            )

    @pytest.mark.asyncio
    async def test_should_raise_service_error_when_db_find_fails(self):
        """WaiverServiceError raised when the initial DB lookup throws."""
        from service.waiverService import renew_waiver, WaiverServiceError
        from service.databaseService import DatabaseServiceError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(side_effect=DatabaseServiceError("query timeout"))

        with pytest.raises(WaiverServiceError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="DB lookup failure must propagate as a service error.",
                expires_at=_new_expires_at(),
            )

    @pytest.mark.asyncio
    async def test_should_not_call_insert_when_waiver_not_found(self):
        """DB insert is never called when the original waiver is not found."""
        from service.waiverService import renew_waiver, WaiverNotFoundError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        mock_db.insert = AsyncMock()

        with pytest.raises(WaiverNotFoundError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="No insert should happen when waiver is not found.",
                expires_at=_new_expires_at(),
            )

        mock_db.insert.assert_not_called()

    @pytest.mark.asyncio
    async def test_should_not_call_insert_when_outside_renewal_window(self):
        """DB insert is never called when the renewal window check fails."""
        from service.waiverService import renew_waiver, WaiverRenewalWindowError

        expires_at = datetime.now(timezone.utc) + timedelta(days=60)
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row(expires_at=expires_at)])
        mock_db.insert = AsyncMock()

        with pytest.raises(WaiverRenewalWindowError):
            await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="No insert should happen when outside the renewal window.",
                expires_at=_new_expires_at(),
            )

        mock_db.insert.assert_not_called()


# ---------------------------------------------------------------------------
# TestRenewWaiverAuditNonBlocking — audit emit failures are non-blocking
# ---------------------------------------------------------------------------

class TestRenewWaiverAuditNonBlocking:

    @pytest.mark.asyncio
    async def test_should_succeed_even_if_audit_emit_raises(self):
        """Renewal succeeds and returns result even when audit event emission throws."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        with patch(
            "service.waiverService.emit_waiver_renewal_requested",
            side_effect=Exception("Kafka unavailable"),
        ):
            result = await renew_waiver(
                db=mock_db,
                token_payload=_make_token(),
                waiver_id=_WAIVER_ID,
                justification="Audit failure must never block the renewal from completing.",
                expires_at=_new_expires_at(),
            )

        # DB insert still happened
        mock_db.insert.assert_called_once()
        assert result["status"] == "requested"


# ---------------------------------------------------------------------------
# TestRenewWaiverTokenClaims — missing/invalid JWT claims
# ---------------------------------------------------------------------------

class TestRenewWaiverTokenClaims:

    @pytest.mark.asyncio
    async def test_should_raise_unauthorized_when_iss_claim_missing(self):
        """WaiverServiceError (UNAUTHORIZED) raised when JWT has no 'iss' claim."""
        from service.waiverService import renew_waiver, WaiverServiceError

        token = _make_token()
        del token["iss"]
        mock_db = AsyncMock()

        with pytest.raises(WaiverServiceError) as exc_info:
            await renew_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id=_WAIVER_ID,
                justification="Token without issuer must be rejected immediately.",
                expires_at=_new_expires_at(),
            )
        assert exc_info.value.code == "UNAUTHORIZED"

    @pytest.mark.asyncio
    async def test_should_raise_unauthorized_when_sub_claim_missing(self):
        """WaiverServiceError (UNAUTHORIZED) raised when JWT has no 'sub' claim."""
        from service.waiverService import renew_waiver, WaiverServiceError

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])

        token = _make_token()
        token.pop("sub", None)
        token.pop("preferred_username", None)

        with pytest.raises(WaiverServiceError) as exc_info:
            await renew_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id=_WAIVER_ID,
                justification="Token without subject must be rejected to prevent anonymous renewals.",
                expires_at=_new_expires_at(),
            )
        assert exc_info.value.code == "UNAUTHORIZED"

    @pytest.mark.asyncio
    async def test_should_set_tenant_id_from_jwt_issuer(self):
        """tenant_id in the response is derived from the JWT issuer realm."""
        from service.waiverService import renew_waiver

        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[_approved_waiver_row()])
        mock_db.insert = AsyncMock(return_value=None)

        token = _make_token(issuer="http://localhost:8080/realms/tenant-123")
        with patch("service.waiverService.emit_waiver_renewal_requested"):
            result = await renew_waiver(
                db=mock_db,
                token_payload=token,
                waiver_id=_WAIVER_ID,
                justification="Tenant ID must come from JWT issuer realm, not the request body.",
                expires_at=_new_expires_at(),
            )

        assert result["tenant_id"] == "tenant-123"
