"""
Unit tests for GET /v1/evidence-packs/{pack_id}:export endpoint
and evidencePackExportService internals.

Covers:
  - _to_iso helper
  - _pack_not_found_error helper
  - _build_evidence_item helper
  - EvidencePackExportService.export — all branches
  - Pydantic validation (invalid / valid UUID)
  - Pack not found in DB  → 400 PACK_NOT_FOUND
  - Pack not found in S3  → 400 PACK_NOT_FOUND
  - Successful export     → 200 with full payload
  - EvidencePackExportError → 500 GENERATION_ERROR
  - Unexpected exception  → 500 GENERATION_ERROR
"""

import uuid as _uuid
import pytest

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi.testclient import TestClient

from service.evidencePackExportService import (
    _to_iso,
    _pack_not_found_error,
    _build_evidence_item,
    EvidencePackExportService,
    EvidencePackExportError,
)
from service.databaseService import DatabaseServiceError


VALID_PACK_ID = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
INVALID_PACK_ID = "not-a-uuid"
ENDPOINT = "/v1/evidence-packs/{pack_id}:export"
DEFAULT_HEADERS = {"x-trace-id": "test-trace-id", "x-request-id": "test-request-id"}


def _url(pack_id: str = VALID_PACK_ID) -> str:
    return ENDPOINT.format(pack_id=pack_id)


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def client():
    """TestClient with auth dependency overridden and heavy deps mocked."""
    with patch("app.main.fetch_realm_public_key"), \
         patch("app.main.validate_issuer", return_value=True):
        from app.main import app, verify_token
        app.dependency_overrides[verify_token] = lambda: {"sub": "test-user", "tenant_id": "test-tenant"}
        yield TestClient(app)
        app.dependency_overrides.pop(verify_token, None)


@pytest.fixture
def export_success_payload():
    """Minimal valid export payload returned by the service."""
    return {
        "pack_id": VALID_PACK_ID,
        "tenant_id": "tenant-123",
        "control_set": "SOC2",
        "time_window": {
            "start": "2025-01-01T00:00:00+00:00",
            "end": "2025-03-31T23:59:59+00:00",
        },
        "status": "generated",
        "requested_by": None,
        "requested_at": "2026-03-24T06:00:00+00:00",
        "completed_at": "2026-03-24T06:00:01+00:00",
        "summary": {
            "total_controls": 3,
            "controls_complete": 2,
            "controls_warning": 1,
            "controls_incomplete": 1,
        },
        "validation_status": "complete",
        "validation_details": {
            "rules_evaluated": 4,
            "rules_passed": 3,
            "rules_warning": 1,
            "rules_failed": 0,
            "findings": [
                {
                    "rule_id": "VAL-004",
                    "severity": "WARNING",
                    "message": "Gap detected",
                    "control_id": "RES-01",
                }
            ],
        },
        "evidence_items": [],
        "export_uri": "https://s3.example.com/evidence-pack.zip?signed=1",
        "created_at": "2026-03-24T06:00:01+00:00",
    }


# ---------------------------------------------------------------------------
# Pydantic / parameter validation
# ---------------------------------------------------------------------------

class TestExportEndpointValidation:
    """Input validation via Pydantic."""

    def test_invalid_uuid_returns_400(self, client):
        response = client.get(_url(INVALID_PACK_ID), headers=DEFAULT_HEADERS)
        assert response.status_code == 400
        body = response.json()
        assert "error" in body

    def test_valid_uuid_passes_validation(self, client, export_success_payload):
        with patch(
            "app.main.EvidencePackExportService.export",
            new=AsyncMock(return_value=export_success_payload),
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db_cls.return_value.connect = AsyncMock()
            mock_db_cls.return_value.disconnect = AsyncMock()
            response = client.get(_url(VALID_PACK_ID), headers=DEFAULT_HEADERS)
        assert response.status_code == 200


# ---------------------------------------------------------------------------
# Pack-not-found paths
# ---------------------------------------------------------------------------

class TestExportEndpointNotFound:
    """PACK_NOT_FOUND returned in both DB and S3 cases."""

    def _not_found_payload(self, pack_id: str = VALID_PACK_ID) -> dict:
        return {
            "error": {
                "code": "PACK_NOT_FOUND",
                "message": f"Evidence pack with ID {pack_id} not found",
                "details": [],
                "trace_id": "abc-123-def",
            }
        }

    def test_pack_not_found_in_db_returns_400(self, client):
        not_found = self._not_found_payload()
        with patch(
            "app.main.EvidencePackExportService.export",
            new=AsyncMock(return_value=not_found),
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db_cls.return_value.connect = AsyncMock()
            mock_db_cls.return_value.disconnect = AsyncMock()
            response = client.get(_url(), headers=DEFAULT_HEADERS)

        assert response.status_code == 400
        body = response.json()
        assert body["error"] == "BAD_REQUEST"
        assert VALID_PACK_ID in body["message"]

    def test_pack_not_found_in_s3_returns_400(self, client):
        """S3 absence also produces PACK_NOT_FOUND via the service."""
        not_found = self._not_found_payload()
        with patch(
            "app.main.EvidencePackExportService.export",
            new=AsyncMock(return_value=not_found),
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db_cls.return_value.connect = AsyncMock()
            mock_db_cls.return_value.disconnect = AsyncMock()
            response = client.get(_url(), headers=DEFAULT_HEADERS)

        assert response.status_code == 400
        assert response.json()["error"] == "BAD_REQUEST"

    def test_not_found_response_returns_400(self, client):
        not_found = self._not_found_payload()
        with patch(
            "app.main.EvidencePackExportService.export",
            new=AsyncMock(return_value=not_found),
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db_cls.return_value.connect = AsyncMock()
            mock_db_cls.return_value.disconnect = AsyncMock()
            response = client.get(_url(), headers={"x-trace-id": "my-trace", "x-request-id": "req-1"})

        assert response.status_code == 400


# ---------------------------------------------------------------------------
# Success path
# ---------------------------------------------------------------------------

class TestExportEndpointSuccess:
    """Happy-path assertions on return shape."""

    @pytest.fixture
    def response(self, client, export_success_payload):
        with patch(
            "app.main.EvidencePackExportService.export",
            new=AsyncMock(return_value=export_success_payload),
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db_cls.return_value.connect = AsyncMock()
            mock_db_cls.return_value.disconnect = AsyncMock()
            return client.get(_url(), headers=DEFAULT_HEADERS)

    def test_status_200(self, response):
        assert response.status_code == 200

    def test_contains_required_top_level_fields(self, response):
        body = response.json()
        for field in (
            "pack_id", "tenant_id", "control_set", "time_window",
            "status", "requested_by", "requested_at", "completed_at",
            "summary", "validation_status", "validation_details",
            "evidence_items", "export_uri", "created_at",
        ):
            assert field in body, f"Missing field: {field}"

    def test_time_window_has_start_and_end(self, response):
        tw = response.json()["time_window"]
        assert "start" in tw and "end" in tw

    def test_summary_has_all_counters(self, response):
        summary = response.json()["summary"]
        for key in ("total_controls", "controls_complete", "controls_warning", "controls_incomplete"):
            assert key in summary

    def test_export_uri_is_presigned_url(self, response):
        uri = response.json()["export_uri"]
        assert uri.startswith("https://")

    def test_custom_trace_id_used_when_provided(self, client, export_success_payload):
        """When x-trace-id header is supplied, that value is used as trace_id."""
        with patch(
            "app.main.EvidencePackExportService.export",
            new=AsyncMock(return_value=export_success_payload),
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db_cls.return_value.connect = AsyncMock()
            mock_db_cls.return_value.disconnect = AsyncMock()
            response = client.get(_url(), headers={"x-trace-id": "custom-trace-id", "x-request-id": "req-1"})
        assert response.status_code == 200
        assert response.headers.get("x-trace-id") == "custom-trace-id"

    def test_trace_id_from_request_header_passed_to_service(self, client, export_success_payload):
        """When x-trace-id header is supplied, that value is passed to the service."""
        captured = {}

        async def _capture_export(self, pack_id, token_payload=None, trace_id="abc-123-def", request_id=""):
            captured["trace_id"] = trace_id
            return export_success_payload

        with patch(
            "app.main.EvidencePackExportService.export",
            new=_capture_export,
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db_cls.return_value.connect = AsyncMock()
            mock_db_cls.return_value.disconnect = AsyncMock()
            response = client.get(_url(), headers=DEFAULT_HEADERS)

        assert response.status_code == 200
        assert captured.get("trace_id") == DEFAULT_HEADERS["x-trace-id"]

    def test_db_disconnect_called_on_success(self, client, export_success_payload):
        with patch(
            "app.main.EvidencePackExportService.export",
            new=AsyncMock(return_value=export_success_payload),
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db = MagicMock()
            mock_db.connect = AsyncMock()
            mock_db.disconnect = AsyncMock()
            mock_db_cls.return_value = mock_db
            client.get(_url(), headers=DEFAULT_HEADERS)

        mock_db.disconnect.assert_awaited_once()


# ---------------------------------------------------------------------------
# _to_iso
# ---------------------------------------------------------------------------

class TestToIso:
    def test_none_returns_none(self):
        assert _to_iso(None) is None

    def test_datetime_with_tzinfo(self):
        dt = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        assert _to_iso(dt) == "2025-01-01T12:00:00+00:00"

    def test_datetime_without_tzinfo_assumes_utc(self):
        dt = datetime(2025, 6, 15, 8, 30, 0)
        assert _to_iso(dt) == "2025-06-15T08:30:00+00:00"

    def test_string_passthrough(self):
        assert _to_iso("2025-01-01T00:00:00Z") == "2025-01-01T00:00:00Z"

    def test_non_datetime_converted_to_str(self):
        assert _to_iso(12345) == "12345"


# ---------------------------------------------------------------------------
# _pack_not_found_error
# ---------------------------------------------------------------------------

class TestPackNotFoundError:
    def test_returns_correct_shape(self):
        result = _pack_not_found_error(VALID_PACK_ID, "my-trace")
        assert result["error"]["code"] == "PACK_NOT_FOUND"
        assert VALID_PACK_ID in result["error"]["message"]
        assert result["error"]["trace_id"] == "my-trace"
        assert result["error"]["details"] == []

    def test_default_trace_id(self):
        result = _pack_not_found_error(VALID_PACK_ID)
        assert result["error"]["trace_id"] == "abc-123-def"


# ---------------------------------------------------------------------------
# _build_evidence_item
# ---------------------------------------------------------------------------

class TestBuildEvidenceItem:
    def _base_item(self, **kwargs):
        base = {
            "item_id": "item-uuid-001",
            "control_id": "AC-01",
            "evidence_type": "other",
            "item_status": "complete",
            "validation_notes": "looks good",
            "artifact_ref": None,
            "sample_events": [],
        }
        base.update(kwargs)
        return base

    def test_basic_fields_mapped(self):
        item = self._base_item()
        result = _build_evidence_item(item, {"AC-01": "Access Control"})
        assert result["item_id"] == "item-uuid-001"
        assert result["control_id"] == "AC-01"
        assert result["control_title"] == "Access Control"
        assert result["status"] == "complete"
        assert result["audit_events_summary"] == {}

    def test_control_title_missing_from_map(self):
        assert _build_evidence_item(self._base_item(), {})["control_title"] == ""

    def test_artifact_ref_does_not_affect_output_fields(self):
        """artifact_ref is no longer surfaced in the response; verify the function
        still runs without error and returns the expected keys."""
        item = self._base_item(artifact_ref="s3://bucket/file.json")
        result = _build_evidence_item(item, {})
        assert result["item_id"] == "item-uuid-001"
        assert result["audit_events_summary"] == {}

    def test_non_audit_evidence_type_returns_empty_audit_summary(self):
        """evidence_type='test_results' is no longer a special case; audit_events_summary
        should be empty and there is no test_results key in the output."""
        item = self._base_item(evidence_type="test_results")
        result = _build_evidence_item(item, {})
        assert result["audit_events_summary"] == {}
        assert "test_results" not in result

    def test_output_has_no_test_results_key(self):
        """The response shape no longer includes a test_results field."""
        item = self._base_item(evidence_type="test_results", test_name=None)
        result = _build_evidence_item(item, {})
        assert "test_results" not in result

    def test_audit_events_summary_populated(self):
        """audit_events_summary now contains pattern, filter, total_count."""
        item = self._base_item(
            evidence_type="audit_events",
            audit_event_query={"pattern": "login", "filter": {"user": "alice"}},
            audit_event_count=42,
        )
        result = _build_evidence_item(item, {})
        aes = result["audit_events_summary"]
        assert aes["pattern"] == "login"
        assert aes["filter"] == {"user": "alice"}
        assert aes["total_count"] == 42
        assert "test_results" not in result

    def test_audit_events_empty_filter_when_no_query(self):
        """When audit_event_query is None the service defaults to {} so
        filter and pattern are both empty / None."""
        item = self._base_item(evidence_type="audit_events", audit_event_query=None)
        aes = _build_evidence_item(item, {})["audit_events_summary"]
        assert aes["filter"] == {}
        assert aes["pattern"] is None


# ---------------------------------------------------------------------------
# EvidencePackExportService.export — shared helpers
# ---------------------------------------------------------------------------

_SAMPLE_PACK = {
    "pack_id": _uuid.UUID(VALID_PACK_ID),
    "tenant_id": "tenant-001",
    "control_set": "SOC2",
    "time_window_start": datetime(2025, 1, 1, tzinfo=timezone.utc),
    "time_window_end": datetime(2025, 3, 31, tzinfo=timezone.utc),
    "status": "generated",
    "total_controls": 2,
    "controls_with_evidence": 1,
    "controls_missing_evidence": 1,
    "validation_status": "complete",
    "validation_details": {"findings": [{"severity": "WARNING", "rule_id": "VAL-001"}]},
    "artifact_refs": {"uri": "s3://bucket/evidence-pack.zip"},
}

_SAMPLE_ITEM = {
    "item_id": "item-001",
    "pack_id": _uuid.UUID(VALID_PACK_ID),
    "control_id": "AC-01",
    "evidence_type": "other",
    "item_status": "complete",
    "validation_notes": None,
    "artifact_ref": None,
    "sample_events": [],
}


def _make_db(packs=None, items=None, controls=None):
    db = MagicMock()

    async def find(table, filters):
        if table == "evidence_packs":
            return packs if packs is not None else [_SAMPLE_PACK]
        if table == "evidence_pack_items":
            return items if items is not None else [_SAMPLE_ITEM]
        if table == "controls":
            return controls if controls is not None else [{"title": "Access Control"}]
        return []

    db.find = find
    return db


@pytest.fixture
def mock_storage():
    with patch("service.evidencePackExportService.S3StorageAdapter") as mock_cls:
        instance = MagicMock()
        instance.get_presigned_url.return_value = "https://s3.example.com/presigned"
        mock_cls.return_value = instance
        yield instance


@pytest.fixture
def mock_config():
    with patch("service.evidencePackExportService.get_config") as mock_cfg:
        mock_cfg.return_value = {"aws": {"s3": {"bucketName": "test-bucket"}}}
        yield mock_cfg


# ---------------------------------------------------------------------------
# EvidencePackExportService.export — unit tests
# ---------------------------------------------------------------------------

class TestEvidencePackExportServiceExport:

    @pytest.fixture(autouse=True)
    def mock_create_task(self):
        """Prevent fire-and-forget call_audit_event from running during unit tests."""
        with patch("service.evidencePackExportService.asyncio.create_task"):
            yield

    @pytest.mark.asyncio
    async def test_db_error_on_pack_fetch_raises_export_error(self, mock_storage, mock_config):
        db = MagicMock()
        db.find = AsyncMock(side_effect=DatabaseServiceError("db down"))
        with pytest.raises(EvidencePackExportError):
            await EvidencePackExportService(db).export(VALID_PACK_ID, token_payload={})

    @pytest.mark.asyncio
    async def test_pack_not_found_in_db_returns_not_found(self, mock_storage, mock_config):
        result = await EvidencePackExportService(_make_db(packs=[])).export(VALID_PACK_ID, token_payload={})
        assert result["error"]["code"] == "PACK_NOT_FOUND"

    @pytest.mark.asyncio
    async def test_no_artifact_uri_returns_not_found(self, mock_storage, mock_config):
        pack = {**_SAMPLE_PACK, "artifact_refs": {}}
        result = await EvidencePackExportService(_make_db(packs=[pack])).export(VALID_PACK_ID, token_payload={})
        assert result["error"]["code"] == "PACK_NOT_FOUND"

    @pytest.mark.asyncio
    async def test_artifact_refs_not_dict_returns_not_found(self, mock_storage, mock_config):
        pack = {**_SAMPLE_PACK, "artifact_refs": None}
        result = await EvidencePackExportService(_make_db(packs=[pack])).export(VALID_PACK_ID, token_payload={})
        assert result["error"]["code"] == "PACK_NOT_FOUND"

    @pytest.mark.asyncio
    async def test_s3_file_not_found_returns_not_found(self, mock_storage, mock_config):
        mock_storage.get_presigned_url.side_effect = FileNotFoundError
        result = await EvidencePackExportService(_make_db()).export(VALID_PACK_ID, token_payload={})
        assert result["error"]["code"] == "PACK_NOT_FOUND"

    @pytest.mark.asyncio
    async def test_db_error_on_items_fetch_raises_export_error(self, mock_storage, mock_config):
        async def find(table, filters):
            if table == "evidence_packs":
                return [_SAMPLE_PACK]
            raise DatabaseServiceError("items db error")

        db = MagicMock()
        db.find = find
        with pytest.raises(EvidencePackExportError):
            await EvidencePackExportService(db).export(VALID_PACK_ID, token_payload={})

    @pytest.mark.asyncio
    async def test_success_returns_full_response(self, mock_storage, mock_config):
        result = await EvidencePackExportService(_make_db()).export(VALID_PACK_ID, token_payload={}, trace_id="t1")
        assert result["pack_id"] == VALID_PACK_ID
        assert result["tenant_id"] == "tenant-001"
        assert result["export_uri"] == "https://s3.example.com/presigned"
        assert result["summary"]["controls_warning"] == 1
        assert len(result["evidence_items"]) == 1

    @pytest.mark.asyncio
    async def test_success_with_no_items(self, mock_storage, mock_config):
        result = await EvidencePackExportService(_make_db(items=[])).export(VALID_PACK_ID, token_payload={})
        assert result["evidence_items"] == []

    @pytest.mark.asyncio
    async def test_controls_warning_counted_correctly(self, mock_storage, mock_config):
        pack = {
            **_SAMPLE_PACK,
            "validation_details": {
                "findings": [
                    {"severity": "WARNING"},
                    {"severity": "WARNING"},
                    {"severity": "INFO"},
                ]
            },
        }
        result = await EvidencePackExportService(_make_db(packs=[pack])).export(VALID_PACK_ID, token_payload={})
        assert result["summary"]["controls_warning"] == 2

    @pytest.mark.asyncio
    async def test_control_title_fetch_failure_falls_back_to_empty(self, mock_storage, mock_config):
        async def find(table, filters):
            if table == "evidence_packs":
                return [_SAMPLE_PACK]
            if table == "evidence_pack_items":
                return [_SAMPLE_ITEM]
            raise DatabaseServiceError("controls db error")

        db = MagicMock()
        db.find = find
        result = await EvidencePackExportService(db).export(VALID_PACK_ID, token_payload={})
        assert result["evidence_items"][0]["control_title"] == ""

    @pytest.mark.asyncio
    async def test_control_not_found_in_db_returns_empty_title(self, mock_storage, mock_config):
        result = await EvidencePackExportService(_make_db(controls=[])).export(VALID_PACK_ID, token_payload={})
        assert result["evidence_items"][0]["control_title"] == ""

    @pytest.mark.asyncio
    async def test_validation_details_non_dict_gives_zero_warnings(self, mock_storage, mock_config):
        pack = {**_SAMPLE_PACK, "validation_details": None}
        result = await EvidencePackExportService(_make_db(packs=[pack])).export(VALID_PACK_ID, token_payload={})
        assert result["summary"]["controls_warning"] == 0

    @pytest.mark.asyncio
    async def test_time_window_iso_formatted(self, mock_storage, mock_config):
        result = await EvidencePackExportService(_make_db()).export(VALID_PACK_ID, token_payload={})
        assert result["time_window"]["start"] == "2025-01-01T00:00:00+00:00"
        assert result["time_window"]["end"] == "2025-03-31T00:00:00+00:00"
# ---------------------------------------------------------------------------
# Error paths
# ---------------------------------------------------------------------------

class TestExportEndpointErrors:
    """GENERATION_ERROR responses for unexpected failures."""

    def _assert_generation_error(self, response):
        assert response.status_code == 500
        body = response.json()
        assert body["error"] == "INTERNAL_SERVER_ERROR"

    def test_evidence_pack_export_error_returns_500(self, client):
        from service.evidencePackExportService import EvidencePackExportError
        with patch(
            "app.main.EvidencePackExportService.export",
            new=AsyncMock(side_effect=EvidencePackExportError("DB failure")),
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db_cls.return_value.connect = AsyncMock()
            mock_db_cls.return_value.disconnect = AsyncMock()
            response = client.get(_url(), headers=DEFAULT_HEADERS)

        self._assert_generation_error(response)

    def test_unexpected_exception_returns_500(self, client):
        with patch(
            "app.main.EvidencePackExportService.export",
            new=AsyncMock(side_effect=RuntimeError("unexpected boom")),
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db_cls.return_value.connect = AsyncMock()
            mock_db_cls.return_value.disconnect = AsyncMock()
            response = client.get(_url(), headers=DEFAULT_HEADERS)

        self._assert_generation_error(response)

    def test_db_disconnect_called_even_on_error(self, client):
        with patch(
            "app.main.EvidencePackExportService.export",
            new=AsyncMock(side_effect=RuntimeError("boom")),
        ), patch("app.main.DatabaseService") as mock_db_cls:
            mock_db = MagicMock()
            mock_db.connect = AsyncMock()
            mock_db.disconnect = AsyncMock()
            mock_db_cls.return_value = mock_db
            client.get(_url(), headers=DEFAULT_HEADERS)

        mock_db.disconnect.assert_awaited_once()
