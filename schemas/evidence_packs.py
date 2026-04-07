from datetime import datetime
from enum import Enum
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


class PackStatus(str, Enum):
    """Evidence pack status values from database constraint."""
    generating = "generating"
    generated = "generated"
    validating = "validating"
    validated = "validated"
    incomplete = "incomplete"
    failed = "failed"
    exported = "exported"


class ValidationStatus(str, Enum):
    """Validation status values from database constraint."""
    complete = "complete"
    incomplete = "incomplete"
    failed = "failed"


class SortField(str, Enum):
    """Allowed sort fields for evidence pack search."""
    requested_at = "requested_at"
    completed_at = "completed_at"
    created_at = "created_at"


class SortOrder(str, Enum):
    """Sort order direction."""
    asc = "asc"
    desc = "desc"


class TimeWindow(BaseModel):
    """Time window for evidence pack."""
    start: datetime
    end: datetime


class PackSummary(BaseModel):
    """Summary statistics for an evidence pack."""
    total_controls: int
    controls_complete: int
    controls_warning: int
    controls_incomplete: int


class TimeRange(BaseModel):
    """Time range filter for searching evidence packs."""
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None

    @field_validator("end_time")
    @classmethod
    def validate_time_range(cls, v, info):
        """Ensure end_time is after start_time if both are provided."""
        if v is not None and info.data.get("start_time") is not None:
            if v < info.data["start_time"]:
                raise ValueError("end_time must be after start_time")
        return v


class EvidencePackSearchFilters(BaseModel):
    """Filters for evidence pack search."""
    model_config = ConfigDict(extra="forbid")
    
    tenant_id: Optional[str] = None  # Optional - always overridden by JWT in endpoint
    control_set: Optional[str] = None
    status: Optional[list[PackStatus]] = None
    time_range: Optional[TimeRange] = None

    @field_validator("status")
    @classmethod
    def validate_status_list(cls, v):
        """Ensure status list is not empty if provided."""
        if v is not None and len(v) == 0:
            raise ValueError("status must contain at least one value")
        return v


class EvidencePackSortConfig(BaseModel):
    """Sort configuration for evidence pack search."""
    model_config = ConfigDict(extra="forbid")
    
    field: SortField = SortField.created_at
    order: SortOrder = SortOrder.desc


class PaginationConfig(BaseModel):
    """Pagination configuration for search."""
    model_config = ConfigDict(extra="forbid")
    
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=25, ge=1, le=100)


class SearchEvidencePacksRequest(BaseModel):
    """Request body for POST /v1/evidence-packs:search endpoint."""
    model_config = ConfigDict(extra="forbid")
    
    filters: EvidencePackSearchFilters
    sort: Optional[EvidencePackSortConfig] = None
    pagination: PaginationConfig = Field(default_factory=PaginationConfig)


class EvidencePackDefinition(BaseModel):
    """Single evidence pack in search results."""
    pack_id: str
    tenant_id: str
    control_set: str
    time_window: TimeWindow
    status: PackStatus
    validation_status: Optional[ValidationStatus] = None
    summary: PackSummary
    requested_by: str
    requested_at: datetime
    completed_at: Optional[datetime] = None
    created_at: datetime


class Pagination(BaseModel):
    """Pagination metadata in response."""
    page: int
    page_size: int
    total_count: int
    total_pages: int


class SearchEvidencePacksResponse(BaseModel):
    """Response for evidence pack search."""
    evidence_packs: list[EvidencePackDefinition]
    pagination: Pagination
