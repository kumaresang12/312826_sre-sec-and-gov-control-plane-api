"""
Tests for the waiver service (service/waiverService.py).

Covers:
  - Role verification (allowed/denied roles)
  - Tenant/user extraction from JWT
  - Duplicate waiver detection
  - Successful waiver creation with DB insert and audit event emission
  - Error handling (DB failures, missing claims)
"""
import sys
import pytest

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

@pytest.fixture(autouse=True)
def _mock_waiver_service_dependencies(monkeypatch):
    """Mock DB/config dependencies to avoid real imports and import-time side effects, scoped per-test."""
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

    # Ensure waiverService is re-imported fresh against patched modules
    monkeypatch.delitem(sys.modules, "service.waiverService", raising=False)


def _make_token(roles=None, sub="user-uuid-abc", username="admin-user",
                issuer="http://localhost:8080/realms/tenant-123", azp="my-client"):
    """Build a mock JWT payload."""
    token = {
        "sub": sub,
        "preferred_username": username,
        "iss": issuer,
        "azp": azp,
        "resource_access": {
            azp: {"roles": roles or ["tenant-admin"]},
        },
        "realm_access": {"roles": roles or ["tenant-admin"]},
    }
    return token


def _valid_scope():
    return {
        "resource_type": "connector",
        "resource_id": "sfdc-connector-v2",
        "action": "execute",
    }


def _valid_agent_model_scope():
    return {
        "resource_type": "agent",
        "resource_id": "canvas-design-assistant",
        "action": "embeddings",
        "model_id": "gpt-4o",
        "usage_type": "embeddings",
        "classification": "restricted",
        "region": "us-east-1",
    }





class TestCheckDuplicateWaiver:

    @pytest.mark.asyncio
    async def test_should_pass_when_no_duplicate_exists(self):
        from service.waiverService import check_duplicate_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        await check_duplicate_waiver(mock_db, "tenant-123", _valid_scope())
        mock_db.find.assert_called_once()

    @pytest.mark.asyncio
    async def test_should_raise_when_duplicate_exists(self):
        from service.waiverService import check_duplicate_waiver, WaiverDuplicateError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[{"id": "existing-uuid-123", "status": "requested"}])
        with pytest.raises(WaiverDuplicateError, match="existing-uuid-123"):
            await check_duplicate_waiver(mock_db, "tenant-123", _valid_scope())

    @pytest.mark.asyncio
    async def test_should_continue_on_db_error(self):
        from service.waiverService import check_duplicate_waiver
        from service.databaseService import DatabaseServiceError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(side_effect=DatabaseServiceError("connection lost"))
        # Should NOT raise — fails open for duplicate check
        await check_duplicate_waiver(mock_db, "tenant-123", _valid_scope())


class TestCreateWaiver:

    @pytest.mark.asyncio
    async def test_should_create_waiver_successfully(self):
        from service.waiverService import create_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        mock_db.insert = AsyncMock()

        token = _make_token()
        expires = datetime.now(timezone.utc) + timedelta(days=30)

        with patch("service.waiverService.emit_waiver_requested"):
            result = await create_waiver(
                db=mock_db,
                token_payload=token,
                scope=_valid_scope(),
                justification="Business critical need for connector access during pilot",
                expires_at=expires,
                evidence_refs=["https://jira.example.com/RISK-1234"],
                metadata={"ticket_id": "JIRA-5678"},
                trace_id="trace-123",
                request_id="req-456",
            )

        assert result["status"] == "requested"
        assert result["tenant_id"] == "tenant-123"
        assert result["requested_by"] == "user-uuid-abc"
        assert result["scope"]["resource_type"] == "connector"
        assert result["renewal_count"] == 0
        assert result["approval_chain"] == []
        assert "waiver_id" in result
        mock_db.insert.assert_called_once()

    @pytest.mark.asyncio
    async def test_should_reject_duplicate_waiver(self):
        from service.waiverService import create_waiver, WaiverDuplicateError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[{"id": "dup-uuid", "status": "approved"}])
        token = _make_token()
        expires = datetime.now(timezone.utc) + timedelta(days=30)

        with pytest.raises(WaiverDuplicateError):
            await create_waiver(
                db=mock_db,
                token_payload=token,
                scope=_valid_scope(),
                justification="Business critical need for connector access during pilot",
                expires_at=expires,
            )

    @pytest.mark.asyncio
    async def test_should_handle_db_insert_failure(self):
        from service.waiverService import create_waiver, WaiverServiceError
        from service.databaseService import DatabaseServiceError
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        mock_db.insert = AsyncMock(side_effect=DatabaseServiceError("insert failed"))
        token = _make_token()
        expires = datetime.now(timezone.utc) + timedelta(days=30)

        with pytest.raises(WaiverServiceError, match="Failed to create waiver"):
            await create_waiver(
                db=mock_db,
                token_payload=token,
                scope=_valid_scope(),
                justification="Business critical need for connector access during pilot",
                expires_at=expires,
            )

    @pytest.mark.asyncio
    async def test_should_emit_audit_event(self):
        from service.waiverService import create_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        mock_db.insert = AsyncMock()
        token = _make_token()
        expires = datetime.now(timezone.utc) + timedelta(days=30)

        with patch("service.waiverService.emit_waiver_requested") as mock_emit:
            await create_waiver(
                db=mock_db,
                token_payload=token,
                scope=_valid_scope(),
                justification="Business critical need for connector access during pilot",
                expires_at=expires,
                trace_id="trace-abc",
            )
            mock_emit.assert_called_once()
            call_kwargs = mock_emit.call_args.kwargs
            assert call_kwargs["scope"] == _valid_scope()
            assert call_kwargs["tenant_id"] == "tenant-123"
            assert call_kwargs["trace_id"] == "trace-abc"

    @pytest.mark.asyncio
    async def test_should_not_fail_if_audit_emission_fails(self):
        from service.waiverService import create_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        mock_db.insert = AsyncMock()
        token = _make_token()
        expires = datetime.now(timezone.utc) + timedelta(days=30)

        with patch("service.waiverService.emit_waiver_requested", side_effect=Exception("kafka down")):
            result = await create_waiver(
                db=mock_db,
                token_payload=token,
                scope=_valid_scope(),
                justification="Business critical need for connector access during pilot",
                expires_at=expires,
            )
            assert result["status"] == "requested"

    @pytest.mark.asyncio
    async def test_should_extract_tenant_from_issuer(self):
        from service.waiverService import create_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        mock_db.insert = AsyncMock()
        token = _make_token(issuer="http://keycloak:8080/realms/my-tenant")
        expires = datetime.now(timezone.utc) + timedelta(days=30)

        with patch("service.waiverService.emit_waiver_requested"):
            result = await create_waiver(
                db=mock_db,
                token_payload=token,
                scope=_valid_scope(),
                justification="Business critical need for connector access during pilot",
                expires_at=expires,
            )
        assert result["tenant_id"] == "my-tenant"


# ---------------------------------------------------------------------------
# Additional coverage tests for error subclasses and edge cases
# ---------------------------------------------------------------------------

class TestErrorSubclasses:
    """Cover error subclass constructors (lines 62, 69, 77, 85)."""

    def test_waiver_forbidden_error(self):
        from service.waiverService import WaiverForbiddenError
        err = WaiverForbiddenError("not allowed")
        assert err.code == "FORBIDDEN"
        assert str(err) == "not allowed"

    def test_waiver_invalid_scope_error(self):
        from service.waiverService import WaiverInvalidScopeError
        err = WaiverInvalidScopeError("bad scope")
        assert err.code == "INVALID_SCOPE"

    def test_waiver_invalid_expiration_error(self):
        from service.waiverService import WaiverInvalidExpirationError
        err = WaiverInvalidExpirationError("too far")
        assert err.code == "INVALID_EXPIRATION"

    def test_waiver_duplicate_error(self):
        from service.waiverService import WaiverDuplicateError
        err = WaiverDuplicateError("existing-id-123")
        assert err.code == "DUPLICATE_WAIVER"
        assert "existing-id-123" in str(err)


class TestDuplicateCheckWithRefinements:
    """Cover optional classification/region filter paths (lines 124, 126)."""

    @pytest.mark.asyncio
    async def test_duplicate_check_with_classification_and_region(self):
        from service.waiverService import check_duplicate_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        scope = {
            "resource_type": "connector",
            "resource_id": "conn-1",
            "action": "deploy",
            "classification": "restricted",
            "region": "eu-west-1",
        }
        await check_duplicate_waiver(mock_db, "tenant-x", scope)
        # Verify classification and region filters were added
        call_kwargs = mock_db.find.call_args[1]
        fields = [f["field"] for f in call_kwargs["filters"]]
        assert "scope_classification" in fields
        assert "scope_region" in fields

    @pytest.mark.asyncio
    async def test_duplicate_check_with_model_scope_fields(self):
        from service.waiverService import check_duplicate_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        await check_duplicate_waiver(mock_db, "tenant-x", _valid_agent_model_scope())
        call_kwargs = mock_db.find.call_args[1]
        fields = [f["field"] for f in call_kwargs["filters"]]
        assert "scope_model_id" in fields
        assert "scope_usage_type" in fields


class TestNaiveDatetime:
    """Cover naive datetime normalization (line 185)."""

    @pytest.mark.asyncio
    async def test_create_waiver_naive_expires_at(self):
        from service.waiverService import create_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        mock_db.insert = AsyncMock()
        token = _make_token()
        # Naive datetime (no tzinfo)
        expires = datetime.now() + timedelta(days=30)

        with patch("service.waiverService.emit_waiver_requested"):
            result = await create_waiver(
                db=mock_db,
                token_payload=token,
                scope=_valid_scope(),
                justification="Business critical need that requires waiver exemption for deployment.",
                expires_at=expires,
            )
        assert result["status"] == "requested"

    @pytest.mark.asyncio
    async def test_create_waiver_persists_model_scope_fields(self):
        from service.waiverService import create_waiver
        mock_db = AsyncMock()
        mock_db.find = AsyncMock(return_value=[])
        mock_db.insert = AsyncMock()
        token = _make_token()
        expires = datetime.now(timezone.utc) + timedelta(days=30)

        with patch("service.waiverService.emit_waiver_requested"):
            result = await create_waiver(
                db=mock_db,
                token_payload=token,
                scope=_valid_agent_model_scope(),
                justification="Business critical need that requires model scoped waiver handling.",
                expires_at=expires,
            )

        inserted_row = mock_db.insert.call_args[1]["row"]
        assert inserted_row["scope_model_id"] == "gpt-4o"
        assert inserted_row["scope_usage_type"] == "embeddings"
        assert inserted_row["scope_action"] == "embeddings"
        assert result["scope"]["model_id"] == "gpt-4o"
        assert result["scope"]["usage_type"] == "embeddings"
