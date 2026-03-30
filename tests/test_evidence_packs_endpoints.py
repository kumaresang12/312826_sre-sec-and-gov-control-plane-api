"""
Tests for evidence packs search endpoint in app/main.py

Covers:
  - POST /v1/evidence-packs:search:
      200 with various filter combinations
      422 on invalid request parameters
      401 when no auth token
      500 on database errors
  - Tenant isolation enforcement
  - Filter, sort, and pagination logic

All DB and service interactions are mocked — no real database needed.
"""
import pytest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app, get_adapter, verify_token
from schemas.evidence_packs import (
    EvidencePackDefinition,
    SearchEvidencePacksResponse,
    Pagination,
    TimeWindow,
    PackSummary,
    PackStatus,
    ValidationStatus,
)
from service.databaseService import DatabaseServiceError


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_evidence_pack(**overrides) -> EvidencePackDefinition:
    """Helper to create an evidence pack definition."""
    data = {
        "pack_id": "770e8400-e29b-41d4-a716-446655440002",
        "tenant_id": "tenant-123",
        "control_set": "SOC2",
        "time_window": TimeWindow(
            start=datetime(2025, 1, 1, tzinfo=timezone.utc),
            end=datetime(2025, 3, 31, 23, 59, 59, tzinfo=timezone.utc),
        ),
        "status": PackStatus.generated,
        "validation_status": ValidationStatus.complete,
        "summary": PackSummary(
            total_controls=12,
            controls_complete=12,
            controls_warning=0,
            controls_incomplete=0,
        ),
        "requested_by": "sec-admin-uuid-xyz",
        "requested_at": datetime(2025, 4, 1, 10, 0, 0, tzinfo=timezone.utc),
        "completed_at": datetime(2025, 4, 1, 10, 2, 15, tzinfo=timezone.utc),
        "created_at": datetime(2025, 4, 1, 10, 0, 0, tzinfo=timezone.utc),
    }
    data.update(overrides)
    return EvidencePackDefinition(**data)


def _make_search_response(packs=None, total_count=None) -> SearchEvidencePacksResponse:
    """Helper to create a search response."""
    if packs is None:
        packs = [_make_evidence_pack()]
    total_count = total_count if total_count is not None else len(packs)
    return SearchEvidencePacksResponse(
        evidence_packs=packs,
        pagination=Pagination(
            page=1,
            page_size=25,
            total_count=total_count,
            total_pages=1 if total_count > 0 else 0,
        ),
    )


MOCK_TOKEN_PAYLOAD = {
    "sub": "test-user",
    "preferred_username": "test.user",
    "iss": "https://keycloak.example.com/realms/tenant-123",
}

TRACE_HEADERS = {"x-trace-id": "trace-123", "x-request-id": "req-456"}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_adapter():
    """Mock database adapter."""
    adapter = MagicMock()
    adapter.find = AsyncMock(return_value=[])
    adapter.count = AsyncMock(return_value=0)
    return adapter


@pytest.fixture
def authed_client(mock_adapter):
    """TestClient with auth and DB adapter bypassed via dependency overrides."""
    app.dependency_overrides[verify_token] = lambda: MOCK_TOKEN_PAYLOAD
    
    async def _override_get_adapter():
        return mock_adapter
    
    app.dependency_overrides[get_adapter] = _override_get_adapter

    mock_db = AsyncMock()
    with patch("app.main.DatabaseService", return_value=mock_db):
        with TestClient(app) as client:
            client.headers.update(TRACE_HEADERS)
            yield client

    app.dependency_overrides.pop(verify_token, None)
    app.dependency_overrides.pop(get_adapter, None)


@pytest.fixture
def unauthed_client():
    """TestClient where auth is NOT overridden (tests auth enforcement)."""
    mock_db = AsyncMock()
    with patch("app.main.DatabaseService", return_value=mock_db):
        with TestClient(app, raise_server_exceptions=False) as client:
            client.headers.update(TRACE_HEADERS)
            yield client


# ---------------------------------------------------------------------------
# POST /v1/evidence-packs:search
# ---------------------------------------------------------------------------


class TestSearchEvidencePacksEndpoint:
    """Tests for POST /v1/evidence-packs:search endpoint."""

    def test_returns_200_with_valid_request(self, authed_client):
        """Test successful search with valid request body."""
        expected = _make_search_response()
        
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            return_value=expected,
        ):
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {"tenant_id": "tenant-123"},
                    "pagination": {"page": 1, "page_size": 25},
                },
            )

        assert response.status_code == 200
        data = response.json()
        assert "evidence_packs" in data
        assert "pagination" in data
        assert len(data["evidence_packs"]) == 1

    def test_passes_control_set_filter_to_service(self, authed_client):
        """Test that control_set filter is passed to service."""
        expected = _make_search_response(packs=[])
        
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {
                        "tenant_id": "tenant-123",
                        "control_set": "SOC2",
                    },
                },
            )

        assert response.status_code == 200
        # Verify service was called with correct filters
        call_args = mock_svc.call_args
        request_body = call_args[0][2]
        assert request_body.filters.control_set == "SOC2"

    def test_passes_status_array_filter_to_service(self, authed_client):
        """Test that status array filter is passed to service."""
        expected = _make_search_response(packs=[])
        
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {
                        "tenant_id": "tenant-123",
                        "status": ["generated", "validated"],
                    },
                },
            )

        assert response.status_code == 200
        call_args = mock_svc.call_args
        request_body = call_args[0][2]
        assert len(request_body.filters.status) == 2
        assert PackStatus.generated in request_body.filters.status
        assert PackStatus.validated in request_body.filters.status

    def test_passes_time_range_filter_to_service(self, authed_client):
        """Test that time_range filter is passed to service."""
        expected = _make_search_response(packs=[])
        
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {
                        "tenant_id": "tenant-123",
                        "time_range": {
                            "start_time": "2025-01-01T00:00:00Z",
                            "end_time": "2025-03-31T23:59:59Z",
                        },
                    },
                },
            )

        assert response.status_code == 200
        call_args = mock_svc.call_args
        request_body = call_args[0][2]
        assert request_body.filters.time_range is not None
        assert request_body.filters.time_range.start_time is not None
        assert request_body.filters.time_range.end_time is not None

    def test_passes_sort_config_to_service(self, authed_client):
        """Test that sort configuration is passed to service."""
        expected = _make_search_response(packs=[])
        
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {"tenant_id": "tenant-123"},
                    "sort": {"field": "completed_at", "order": "asc"},
                },
            )

        assert response.status_code == 200
        call_args = mock_svc.call_args
        request_body = call_args[0][2]
        assert request_body.sort is not None
        assert request_body.sort.field.value == "completed_at"
        assert request_body.sort.order.value == "asc"

    def test_passes_pagination_to_service(self, authed_client):
        """Test that pagination configuration is passed to service."""
        expected = _make_search_response(packs=[])
        
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {"tenant_id": "tenant-123"},
                    "pagination": {"page": 2, "page_size": 50},
                },
            )

        assert response.status_code == 200
        call_args = mock_svc.call_args
        request_body = call_args[0][2]
        assert request_body.pagination.page == 2
        assert request_body.pagination.page_size == 50

    def test_enforces_tenant_isolation_from_jwt(self, authed_client):
        """Test that tenant_id is extracted from JWT and overrides request."""
        expected = _make_search_response(packs=[])
        
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            # Try to search for different tenant - should be overridden
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {"tenant_id": "different-tenant"},
                },
            )

        assert response.status_code == 200
        # Verify tenant_id from JWT was used, not from request
        call_args = mock_svc.call_args
        tenant_id_arg = call_args[0][1]
        assert tenant_id_arg == "tenant-123"

    def test_returns_422_for_invalid_page_size(self, authed_client):
        """Test that invalid page_size returns 422."""
        response = authed_client.post(
            "/v1/evidence-packs:search",
            json={
                "filters": {"tenant_id": "tenant-123"},
                "pagination": {"page": 1, "page_size": 101},  # Max is 100
            },
        )

        assert response.status_code == 422

    def test_returns_422_for_zero_page_size(self, authed_client):
        """Test that page_size < 1 returns 422."""
        response = authed_client.post(
            "/v1/evidence-packs:search",
            json={
                "filters": {"tenant_id": "tenant-123"},
                "pagination": {"page": 1, "page_size": 0},
            },
        )

        assert response.status_code == 422

    def test_returns_422_for_invalid_status(self, authed_client):
        """Test that invalid status value returns 422."""
        response = authed_client.post(
            "/v1/evidence-packs:search",
            json={
                "filters": {
                    "tenant_id": "tenant-123",
                    "status": ["invalid_status"],
                },
            },
        )

        assert response.status_code == 422

    def test_returns_422_for_empty_status_array(self, authed_client):
        """Test that empty status array returns 422."""
        response = authed_client.post(
            "/v1/evidence-packs:search",
            json={
                "filters": {
                    "tenant_id": "tenant-123",
                    "status": [],
                },
            },
        )

        assert response.status_code == 422

    def test_returns_422_for_invalid_sort_field(self, authed_client):
        """Test that invalid sort field returns 422."""
        response = authed_client.post(
            "/v1/evidence-packs:search",
            json={
                "filters": {"tenant_id": "tenant-123"},
                "sort": {"field": "invalid_field", "order": "asc"},
            },
        )

        assert response.status_code == 422

    def test_returns_422_for_invalid_time_range(self, authed_client):
        """Test that end_time < start_time returns 422."""
        response = authed_client.post(
            "/v1/evidence-packs:search",
            json={
                "filters": {
                    "tenant_id": "tenant-123",
                    "time_range": {
                        "start_time": "2025-03-31T23:59:59Z",
                        "end_time": "2025-01-01T00:00:00Z",
                    },
                },
            },
        )

        assert response.status_code == 422

    def test_returns_422_for_extra_fields_in_request(self, authed_client):
        """Test that extra fields in request body return 422."""
        response = authed_client.post(
            "/v1/evidence-packs:search",
            json={
                "filters": {"tenant_id": "tenant-123"},
                "unknown_field": "value",
            },
        )

        assert response.status_code == 422

    def test_returns_401_when_no_auth_token(self, unauthed_client):
        """Test that missing auth token returns 401."""
        response = unauthed_client.post(
            "/v1/evidence-packs:search",
            json={
                "filters": {"tenant_id": "tenant-123"},
            },
        )

        assert response.status_code == 401  # Missing auth token returns 401

    def test_returns_500_on_database_error(self, authed_client):
        """Test that database errors return 500."""
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            side_effect=DatabaseServiceError("Database connection failed"),
        ):
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {"tenant_id": "tenant-123"},
                },
            )

        assert response.status_code == 500

    def test_returns_empty_results_when_no_packs_match(self, authed_client):
        """Test that empty results are returned when no packs match filters."""
        expected = _make_search_response(packs=[], total_count=0)
        
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            return_value=expected,
        ):
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {
                        "tenant_id": "tenant-123",
                        "control_set": "NONEXISTENT",
                    },
                },
            )

        assert response.status_code == 200
        data = response.json()
        assert len(data["evidence_packs"]) == 0
        assert data["pagination"]["total_count"] == 0
        assert data["pagination"]["total_pages"] == 0

    def test_includes_trace_headers_in_response(self, authed_client):
        """Test that trace headers are included in response."""
        expected = _make_search_response()
        
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            return_value=expected,
        ):
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {"tenant_id": "tenant-123"},
                },
            )

        assert response.status_code == 200
        assert response.headers.get("x-trace-id") == "trace-123"
        assert response.headers.get("x-request-id") == "req-456"

    def test_handles_multiple_filters_combined(self, authed_client):
        """Test that multiple filters can be combined."""
        expected = _make_search_response()
        
        with patch(
            "app.main.evidencePacksService.search_evidence_packs_service",
            new_callable=AsyncMock,
            return_value=expected,
        ) as mock_svc:
            response = authed_client.post(
                "/v1/evidence-packs:search",
                json={
                    "filters": {
                        "tenant_id": "tenant-123",
                        "control_set": "SOC2",
                        "status": ["generated", "validated"],
                        "time_range": {
                            "start_time": "2025-01-01T00:00:00Z",
                            "end_time": "2025-03-31T23:59:59Z",
                        },
                    },
                    "sort": {"field": "requested_at", "order": "desc"},
                    "pagination": {"page": 1, "page_size": 25},
                },
            )

        assert response.status_code == 200
        # Verify all filters were passed
        call_args = mock_svc.call_args
        request_body = call_args[0][2]
        assert request_body.filters.control_set == "SOC2"
        assert len(request_body.filters.status) == 2
        assert request_body.filters.time_range is not None
        assert request_body.sort.field.value == "requested_at"
