"""
Tests for service.evidencePacksService module.

Covers:
  - _map_sort_field_to_db_column: API field to DB column mapping
  - _map_evidence_pack: DB row to schema mapping
  - search_evidence_packs_service: main search logic with filters, sort, pagination
  
All database interactions are mocked.
"""
import pytest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from service.evidencePacksService import (
    _map_sort_field_to_db_column,
    _map_evidence_pack,
    search_evidence_packs_service,
    EVIDENCE_PACKS_TABLE,
)
from schemas.evidence_packs import (
    SearchEvidencePacksRequest,
    EvidencePackSearchFilters,
    EvidencePackSortConfig,
    PaginationConfig,
    SortField,
    SortOrder,
    PackStatus,
    TimeRange,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_db_row(**overrides):
    """Helper to create a mock database row."""
    data = {
        "pack_id": uuid4(),
        "tenant_id": "tenant-123",
        "control_set": "SOC2",
        "time_window_start": datetime(2025, 1, 1, tzinfo=timezone.utc),
        "time_window_end": datetime(2025, 3, 31, 23, 59, 59, tzinfo=timezone.utc),
        "status": "generated",
        "validation_status": "complete",
        "total_controls": 12,
        "controls_with_evidence": 12,
        "controls_missing_evidence": 0,
        "generated_by": uuid4(),
        "created_at": datetime(2025, 4, 1, 10, 0, 0, tzinfo=timezone.utc),
        "updated_at": datetime(2025, 4, 1, 10, 2, 15, tzinfo=timezone.utc),
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# _map_sort_field_to_db_column
# ---------------------------------------------------------------------------


class TestMapSortFieldToDbColumn:
    """Tests for _map_sort_field_to_db_column helper."""

    def test_maps_requested_at_to_created_at(self):
        result = _map_sort_field_to_db_column(SortField.requested_at)
        assert result == "created_at"

    def test_maps_completed_at_to_updated_at(self):
        result = _map_sort_field_to_db_column(SortField.completed_at)
        assert result == "updated_at"

    def test_maps_created_at_to_created_at(self):
        result = _map_sort_field_to_db_column(SortField.created_at)
        assert result == "created_at"


# ---------------------------------------------------------------------------
# _map_evidence_pack
# ---------------------------------------------------------------------------


class TestMapEvidencePack:
    """Tests for _map_evidence_pack helper."""

    def test_maps_all_required_fields(self):
        row = _make_db_row()
        result = _map_evidence_pack(row)

        assert result.pack_id == str(row["pack_id"])
        assert result.tenant_id == row["tenant_id"]
        assert result.control_set == row["control_set"]
        assert result.status == PackStatus.generated
        assert result.validation_status.value == "complete"
        assert result.requested_by == str(row["generated_by"])

    def test_maps_time_window_correctly(self):
        row = _make_db_row()
        result = _map_evidence_pack(row)

        assert result.time_window.start == row["time_window_start"]
        assert result.time_window.end == row["time_window_end"]

    def test_maps_summary_statistics(self):
        row = _make_db_row(
            total_controls=15,
            controls_with_evidence=12,
            controls_missing_evidence=3,
        )
        result = _map_evidence_pack(row)

        assert result.summary.total_controls == 15
        assert result.summary.controls_complete == 12
        assert result.summary.controls_warning == 0
        assert result.summary.controls_incomplete == 3

    def test_maps_timestamps_correctly(self):
        row = _make_db_row()
        result = _map_evidence_pack(row)

        assert result.requested_at == row["created_at"]
        assert result.completed_at == row["updated_at"]
        assert result.created_at == row["created_at"]

    def test_handles_null_validation_status(self):
        row = _make_db_row(validation_status=None)
        result = _map_evidence_pack(row)

        assert result.validation_status is None

    def test_handles_null_updated_at(self):
        row = _make_db_row()
        del row["updated_at"]
        result = _map_evidence_pack(row)

        assert result.completed_at is None


# ---------------------------------------------------------------------------
# search_evidence_packs_service
# ---------------------------------------------------------------------------


class TestSearchEvidencePacksService:
    """Tests for search_evidence_packs_service function."""

    @pytest.fixture
    def mock_adapter(self):
        """Mock database adapter."""
        adapter = MagicMock()
        adapter.find = AsyncMock(return_value=[])
        adapter.count = AsyncMock(return_value=0)
        return adapter

    @pytest.mark.asyncio
    async def test_always_adds_tenant_id_filter(self, mock_adapter):
        """Test that tenant_id filter is always added for isolation."""
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(tenant_id="tenant-123")
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        # Verify tenant_id was included in filters
        call_args = mock_adapter.find.call_args
        filters = call_args[1]["filters"]
        assert any(f["field"] == "tenant_id" and f["value"] == "tenant-123" for f in filters)

    @pytest.mark.asyncio
    async def test_adds_control_set_filter_when_provided(self, mock_adapter):
        """Test that control_set filter is added when provided."""
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(
                tenant_id="tenant-123",
                control_set="SOC2",
            )
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        call_args = mock_adapter.find.call_args
        filters = call_args[1]["filters"]
        assert any(f["field"] == "control_set" and f["value"] == "SOC2" for f in filters)

    @pytest.mark.asyncio
    async def test_adds_status_in_filter_when_provided(self, mock_adapter):
        """Test that status filter uses IN operator for array matching."""
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(
                tenant_id="tenant-123",
                status=[PackStatus.generated, PackStatus.validated],
            )
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        call_args = mock_adapter.find.call_args
        filters = call_args[1]["filters"]
        status_filter = next(f for f in filters if f["field"] == "status")
        assert status_filter["operator"] == "in"
        assert "generated" in status_filter["value"]
        assert "validated" in status_filter["value"]

    @pytest.mark.asyncio
    async def test_adds_time_range_filters_when_provided(self, mock_adapter):
        """Test that time_range adds both gte and lte filters."""
        start_time = datetime(2025, 1, 1, tzinfo=timezone.utc)
        end_time = datetime(2025, 3, 31, tzinfo=timezone.utc)
        
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(
                tenant_id="tenant-123",
                time_range=TimeRange(start_time=start_time, end_time=end_time),
            )
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        call_args = mock_adapter.find.call_args
        filters = call_args[1]["filters"]
        
        # time_window_end >= start_time
        assert any(
            f["field"] == "time_window_end"
            and f["operator"] == "gte"
            and f["value"] == start_time
            for f in filters
        )
        
        # time_window_start <= end_time
        assert any(
            f["field"] == "time_window_start"
            and f["operator"] == "lte"
            and f["value"] == end_time
            for f in filters
        )

    @pytest.mark.asyncio
    async def test_adds_only_start_time_filter_when_end_time_missing(self, mock_adapter):
        """Test that only start_time filter is added if end_time is missing."""
        start_time = datetime(2025, 1, 1, tzinfo=timezone.utc)
        
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(
                tenant_id="tenant-123",
                time_range=TimeRange(start_time=start_time),
            )
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        call_args = mock_adapter.find.call_args
        filters = call_args[1]["filters"]
        
        assert any(f["field"] == "time_window_end" for f in filters)
        assert not any(f["field"] == "time_window_start" for f in filters)

    @pytest.mark.asyncio
    async def test_uses_default_sort_when_not_provided(self, mock_adapter):
        """Test that default sort is created_at DESC."""
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(tenant_id="tenant-123")
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        call_args = mock_adapter.find.call_args
        assert call_args[1]["order_by"] == "created_at"
        assert call_args[1]["order_dir"] == "DESC"

    @pytest.mark.asyncio
    async def test_uses_custom_sort_when_provided(self, mock_adapter):
        """Test that custom sort configuration is applied."""
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(tenant_id="tenant-123"),
            sort=EvidencePackSortConfig(
                field=SortField.completed_at,
                order=SortOrder.asc,
            ),
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        call_args = mock_adapter.find.call_args
        assert call_args[1]["order_by"] == "updated_at"  # completed_at maps to updated_at
        assert call_args[1]["order_dir"] == "ASC"

    @pytest.mark.asyncio
    async def test_applies_pagination_correctly(self, mock_adapter):
        """Test that pagination is applied with correct limit and offset."""
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(tenant_id="tenant-123"),
            pagination=PaginationConfig(page=3, page_size=10),
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        call_args = mock_adapter.find.call_args
        assert call_args[1]["limit"] == 10
        assert call_args[1]["offset"] == 20  # (page 3 - 1) * 10

    @pytest.mark.asyncio
    async def test_calls_count_and_find_in_parallel(self, mock_adapter):
        """Test that count and find are called (via asyncio.gather)."""
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(tenant_id="tenant-123")
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        mock_adapter.count.assert_awaited_once()
        mock_adapter.find.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_returns_correct_pagination_metadata(self, mock_adapter):
        """Test that pagination metadata is calculated correctly."""
        mock_adapter.count.return_value = 47
        mock_adapter.find.return_value = []
        
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(tenant_id="tenant-123"),
            pagination=PaginationConfig(page=2, page_size=25),
        )

        result = await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        assert result.pagination.page == 2
        assert result.pagination.page_size == 25
        assert result.pagination.total_count == 47
        assert result.pagination.total_pages == 2  # ceil(47/25)

    @pytest.mark.asyncio
    async def test_returns_empty_list_when_no_results(self, mock_adapter):
        """Test that empty results return empty list and zero pagination."""
        mock_adapter.count.return_value = 0
        mock_adapter.find.return_value = []
        
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(tenant_id="tenant-123")
        )

        result = await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        assert len(result.evidence_packs) == 0
        assert result.pagination.total_count == 0
        assert result.pagination.total_pages == 0

    @pytest.mark.asyncio
    async def test_maps_db_rows_to_schema(self, mock_adapter):
        """Test that database rows are mapped to EvidencePackDefinition."""
        row1 = _make_db_row(pack_id=uuid4())
        row2 = _make_db_row(pack_id=uuid4())
        
        mock_adapter.count.return_value = 2
        mock_adapter.find.return_value = [row1, row2]
        
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(tenant_id="tenant-123")
        )

        result = await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        assert len(result.evidence_packs) == 2
        assert result.evidence_packs[0].pack_id == str(row1["pack_id"])
        assert result.evidence_packs[1].pack_id == str(row2["pack_id"])

    @pytest.mark.asyncio
    async def test_uses_correct_table_name(self, mock_adapter):
        """Test that correct table name is used for queries."""
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(tenant_id="tenant-123")
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        # Verify table name in both count and find calls
        count_call = mock_adapter.count.call_args
        assert count_call[0][0] == EVIDENCE_PACKS_TABLE
        
        find_call = mock_adapter.find.call_args
        assert find_call[0][0] == EVIDENCE_PACKS_TABLE

    @pytest.mark.asyncio
    async def test_combines_all_filters_correctly(self, mock_adapter):
        """Test that all filter types can be combined in one query."""
        request = SearchEvidencePacksRequest(
            filters=EvidencePackSearchFilters(
                tenant_id="tenant-123",
                control_set="SOC2",
                status=[PackStatus.generated],
                time_range=TimeRange(
                    start_time=datetime(2025, 1, 1, tzinfo=timezone.utc),
                    end_time=datetime(2025, 3, 31, tzinfo=timezone.utc),
                ),
            )
        )

        await search_evidence_packs_service(mock_adapter, "tenant-123", request)

        call_args = mock_adapter.find.call_args
        filters = call_args[1]["filters"]
        
        # Should have: tenant_id, control_set, status, time_window_end, time_window_start
        assert len(filters) == 5
        assert any(f["field"] == "tenant_id" for f in filters)
        assert any(f["field"] == "control_set" for f in filters)
        assert any(f["field"] == "status" for f in filters)
        assert any(f["field"] == "time_window_end" for f in filters)
        assert any(f["field"] == "time_window_start" for f in filters)
