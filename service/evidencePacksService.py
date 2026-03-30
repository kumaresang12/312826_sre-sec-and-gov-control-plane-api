import math
import logging
from typing import Any

from schemas.evidence_packs import (
    EvidencePackDefinition,
    SearchEvidencePacksRequest,
    SearchEvidencePacksResponse,
    Pagination,
    TimeWindow,
    PackSummary,
    SortField,
)
from service.databaseService import DatabaseService

logger = logging.getLogger(__name__)

EVIDENCE_PACKS_TABLE = "evidence_packs"


class EvidencePackNotFoundError(Exception):
    """Raised when an evidence pack is not found."""
    def __init__(self, pack_id: str):
        super().__init__(f"Evidence pack '{pack_id}' not found")
        self.pack_id = pack_id


def _map_sort_field_to_db_column(sort_field: SortField) -> str:
    """Map API sort field names to database column names."""
    mapping = {
        SortField.requested_at: "created_at",
        SortField.completed_at: "updated_at",
        SortField.created_at: "created_at",
    }
    return mapping.get(sort_field, "created_at")


def _map_evidence_pack(row: dict) -> EvidencePackDefinition:
    """Map a database row to an EvidencePackDefinition schema."""
    # Calculate summary statistics
    total_controls = row.get("total_controls", 0)
    controls_with_evidence = row.get("controls_with_evidence", 0)
    controls_missing = row.get("controls_missing_evidence", 0)
    
    # Warning count: we don't have a direct field, so calculate as:
    # controls that have evidence but might not be complete
    # For now, default to 0 as DB schema doesn't track warnings separately
    controls_warning = 0
    
    # Complete controls = controls with evidence minus any warnings
    controls_complete = controls_with_evidence - controls_warning
    
    return EvidencePackDefinition(
        pack_id=str(row["pack_id"]),
        tenant_id=row["tenant_id"],
        control_set=row["control_set"],
        time_window=TimeWindow(
            start=row["time_window_start"],
            end=row["time_window_end"],
        ),
        status=row["status"],
        validation_status=row.get("validation_status"),
        summary=PackSummary(
            total_controls=total_controls,
            controls_complete=controls_complete,
            controls_warning=controls_warning,
            controls_incomplete=controls_missing,
        ),
        requested_by=str(row["generated_by"]),
        requested_at=row["created_at"],
        completed_at=row.get("updated_at"),
        created_at=row["created_at"],
    )


async def search_evidence_packs_service(
    adapter: DatabaseService,
    tenant_id: str,
    request: SearchEvidencePacksRequest,
) -> SearchEvidencePacksResponse:
    """
    Search evidence packs with filters, sorting, and pagination.
    
    Args:
        adapter: Database service adapter
        tenant_id: Tenant ID from JWT token (enforces tenant isolation)
        request: Search request with filters, sort, and pagination
        
    Returns:
        SearchEvidencePacksResponse with matching packs and pagination info
    """
    logger.debug(
        "search_evidence_packs_service called with tenant_id=%s, filters=%s",
        tenant_id,
        request.filters,
    )
    
    # Build filters - ALWAYS include tenant_id for isolation
    filters: list[dict[str, Any]] = [
        {"field": "tenant_id", "value": tenant_id}
    ]
    
    # Add control_set filter if provided
    if request.filters.control_set:
        filters.append({"field": "control_set", "value": request.filters.control_set})
    
    # Add status filter (IN operator for array matching)
    if request.filters.status:
        status_values = [s.value for s in request.filters.status]
        filters.append({"field": "status", "operator": "in", "value": status_values})
    
    # Add time range filters
    if request.filters.time_range:
        if request.filters.time_range.start_time:
            # time_window_end >= start_time (pack ends after search starts)
            filters.append({
                "field": "time_window_end",
                "operator": "gte",
                "value": request.filters.time_range.start_time,
            })
        
        if request.filters.time_range.end_time:
            # time_window_start <= end_time (pack starts before search ends)
            filters.append({
                "field": "time_window_start",
                "operator": "lte",
                "value": request.filters.time_range.end_time,
            })
    
    # Determine sort configuration
    sort_config = request.sort if request.sort else None
    order_by = None
    order_dir = "DESC"
    
    if sort_config:
        order_by = _map_sort_field_to_db_column(sort_config.field)
        order_dir = sort_config.order.value.upper()
    else:
        # Default sort by created_at DESC
        order_by = "created_at"
        order_dir = "DESC"
    
    # Calculate pagination
    page = request.pagination.page
    page_size = request.pagination.page_size
    offset = (page - 1) * page_size
    
    # Execute count and find in parallel
    import asyncio
    total_count, paginated_rows = await asyncio.gather(
        adapter.count(EVIDENCE_PACKS_TABLE, filters=filters),
        adapter.find(
            EVIDENCE_PACKS_TABLE,
            filters=filters,
            order_by=order_by,
            order_dir=order_dir,
            limit=page_size,
            offset=offset,
        )
    )
    
    # Calculate total pages
    total_pages = math.ceil(total_count / page_size) if total_count > 0 else 0
    
    # Map rows to schema
    evidence_packs = [_map_evidence_pack(row) for row in paginated_rows]
    
    logger.debug(
        "Returning %d evidence packs (page %d/%d), total_count=%d",
        len(evidence_packs),
        page,
        total_pages,
        total_count,
    )
    
    return SearchEvidencePacksResponse(
        evidence_packs=evidence_packs,
        pagination=Pagination(
            page=page,
            page_size=page_size,
            total_count=total_count,
            total_pages=total_pages,
        ),
    )
