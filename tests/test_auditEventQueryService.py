"""
Tests for service.auditEventQueryService module.

Covers:
  - retrieve_audit_events() : input validation, filter building, error translation

No real database is needed — DatabaseService is fully mocked.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock


# ---------------------------------------------------------------------------
# retrieve_audit_events — input validation
# ---------------------------------------------------------------------------

class TestAuditEventQueryServiceValidation:
    """Input-validation paths in retrieve_audit_events."""

    def _make_svc(self):
        from service.auditEventQueryService import AuditEventQueryService
        db = MagicMock()
        db.find = AsyncMock(return_value=[])
        return AuditEventQueryService(db)

    @pytest.mark.asyncio
    async def test_empty_event_type_raises(self):
        svc = self._make_svc()
        with pytest.raises(ValueError, match="event_type must be a non-empty string"):
            await svc.retrieve_audit_events("")

    @pytest.mark.asyncio
    async def test_blank_event_type_raises(self):
        svc = self._make_svc()
        with pytest.raises(ValueError, match="event_type must be a non-empty string"):
            await svc.retrieve_audit_events("   ")

    @pytest.mark.asyncio
    async def test_blank_reason_code_raises(self):
        svc = self._make_svc()
        with pytest.raises(ValueError, match="reason_code must be a non-empty string"):
            await svc.retrieve_audit_events("policy.denied", reason_code="   ")

    @pytest.mark.asyncio
    async def test_empty_list_reason_code_raises(self):
        svc = self._make_svc()
        with pytest.raises(ValueError, match="reason_code must be a non-empty list"):
            await svc.retrieve_audit_events("policy.denied", reason_code=[])

    @pytest.mark.asyncio
    async def test_blank_item_in_list_reason_code_raises(self):
        svc = self._make_svc()
        with pytest.raises(ValueError, match="non-empty string"):
            await svc.retrieve_audit_events("policy.denied", reason_code=["CROSS_REGION", "  "])

    @pytest.mark.asyncio
    async def test_unsupported_type_reason_code_raises(self):
        svc = self._make_svc()
        with pytest.raises(ValueError, match="reason_code must be a str or list"):
            await svc.retrieve_audit_events("policy.denied", reason_code=123)


# ---------------------------------------------------------------------------
# retrieve_audit_events — filter building (happy path)
# ---------------------------------------------------------------------------

class TestAuditEventQueryServiceSuccess:
    """Happy-path and filter-building tests."""

    def _make_svc(self, rows=None):
        from service.auditEventQueryService import AuditEventQueryService
        db = MagicMock()
        db.find = AsyncMock(return_value=rows or [])
        return AuditEventQueryService(db), db

    @pytest.mark.asyncio
    async def test_returns_rows_from_db(self):
        rows = [{"event_type": "policy.denied", "actor_id": "svc-x"}]
        svc, _ = self._make_svc(rows)
        result = await svc.retrieve_audit_events("policy.denied")
        assert result == rows

    @pytest.mark.asyncio
    async def test_event_type_filter_is_always_included(self):
        svc, db = self._make_svc()
        await svc.retrieve_audit_events("policy.denied")
        filters = db.find.call_args.kwargs["filters"]
        assert {"field": "event_type", "value": "policy.denied"} in filters

    @pytest.mark.asyncio
    async def test_reason_code_appends_jsonb_array_filter(self):
        svc, db = self._make_svc()
        await svc.retrieve_audit_events("policy.denied", reason_code="CROSS_REGION")
        filters = db.find.call_args.kwargs["filters"]
        assert {
            "field": "payload.response_payload.reasons",
            "json_array_key": "code",
            "value": "CROSS_REGION",
        } in filters

    @pytest.mark.asyncio
    async def test_reason_code_list_appends_in_filter(self):
        svc, db = self._make_svc()
        await svc.retrieve_audit_events("policy.denied", reason_code=["CROSS_REGION", "HIGH_RISK"])
        filters = db.find.call_args.kwargs["filters"]
        assert {
            "field": "payload.response_payload.reasons",
            "json_array_key": "code",
            "operator": "in",
            "value": ["CROSS_REGION", "HIGH_RISK"],
        } in filters

    @pytest.mark.asyncio
    async def test_reason_code_single_item_list_appends_in_filter(self):
        svc, db = self._make_svc()
        await svc.retrieve_audit_events("policy.denied", reason_code=["CROSS_REGION"])
        filters = db.find.call_args.kwargs["filters"]
        assert {
            "field": "payload.response_payload.reasons",
            "json_array_key": "code",
            "operator": "in",
            "value": ["CROSS_REGION"],
        } in filters

    @pytest.mark.asyncio
    async def test_none_reason_code_not_added(self):
        svc, db = self._make_svc()
        await svc.retrieve_audit_events("policy.denied", reason_code=None)
        filters = db.find.call_args.kwargs["filters"]
        assert not any(f.get("json_array_key") == "code" for f in filters)

    @pytest.mark.asyncio
    async def test_reason_code_with_whitespace_is_stripped_in_filter(self):
        """Scalar reason_code with surrounding whitespace is normalised before the DB filter."""
        svc, db = self._make_svc()
        await svc.retrieve_audit_events("policy.denied", reason_code="  CROSS_REGION  ")
        filters = db.find.call_args.kwargs["filters"]
        assert {
            "field": "payload.response_payload.reasons",
            "json_array_key": "code",
            "value": "CROSS_REGION",
        } in filters

    @pytest.mark.asyncio
    async def test_reason_code_list_with_whitespace_is_stripped_in_filter(self):
        """List reason_code entries with surrounding whitespace are normalised before the DB filter."""
        svc, db = self._make_svc()
        await svc.retrieve_audit_events("policy.denied", reason_code=["  CROSS_REGION  ", " HIGH_RISK "])
        filters = db.find.call_args.kwargs["filters"]
        assert {
            "field": "payload.response_payload.reasons",
            "json_array_key": "code",
            "operator": "in",
            "value": ["CROSS_REGION", "HIGH_RISK"],
        } in filters

    @pytest.mark.asyncio
    async def test_attribute_filters_added_as_field_filters(self):
        svc, db = self._make_svc()
        await svc.retrieve_audit_events("policy.denied", actor_id="svc-x")
        filters = db.find.call_args.kwargs["filters"]
        assert {"field": "actor_id", "value": "svc-x"} in filters

    @pytest.mark.asyncio
    async def test_limit_forwarded_to_db(self):
        svc, db = self._make_svc()
        await svc.retrieve_audit_events("policy.denied", limit=10)
        assert db.find.call_args.kwargs["limit"] == 10

    @pytest.mark.asyncio
    async def test_order_is_timestamp_asc(self):
        svc, db = self._make_svc()
        await svc.retrieve_audit_events("policy.denied")
        assert db.find.call_args.kwargs["order_by"] == "timestamp"
        assert db.find.call_args.kwargs["order_dir"] == "ASC"


# ---------------------------------------------------------------------------
# retrieve_audit_events — error handling
# ---------------------------------------------------------------------------

class TestAuditEventQueryServiceErrorHandling:
    """DatabaseServiceError is translated to AuditEventQueryError."""

    @pytest.mark.asyncio
    async def test_db_error_raises_audit_query_error(self):
        from service.auditEventQueryService import AuditEventQueryService, AuditEventQueryError
        from service.databaseService import DatabaseServiceError
        db = MagicMock()
        db.find = AsyncMock(side_effect=DatabaseServiceError("DB down"))
        svc = AuditEventQueryService(db)
        with pytest.raises(AuditEventQueryError, match="Failed to retrieve audit events"):
            await svc.retrieve_audit_events("policy.denied")
