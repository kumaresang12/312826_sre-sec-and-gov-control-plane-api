from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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
    """Time range for evidence collection. end must not be in the future."""

    start: datetime
    end: datetime

    @field_validator("start", "end", mode="before")
    @classmethod
    def _coerce_z_suffix(cls, v: object) -> object:
        """Accept ISO-8601 strings with a literal 'Z' suffix."""
        if isinstance(v, str):
            text = v.strip()
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            return datetime.fromisoformat(text)
        return v

    @model_validator(mode="after")
    def _validate_window(self) -> "TimeWindow":
        """Enforce: start < end and end <= now (UTC)."""
        now = datetime.now(timezone.utc)
        start = (
            self.start.astimezone(timezone.utc)
            if self.start.tzinfo
            else self.start.replace(tzinfo=timezone.utc)
        )
        end = (
            self.end.astimezone(timezone.utc)
            if self.end.tzinfo
            else self.end.replace(tzinfo=timezone.utc)
        )
        if end > now:
            raise ValueError("time_window.end cannot be in the future.")
        if start >= end:
            raise ValueError("time_window.start must be before time_window.end.")
        return self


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


class GenerateEvidencePackRequest(BaseModel):
    """Request body for POST /v1/evidence-packs:generate.

    Security note: tenant_id is accepted here for routing context, but the
    authoritative tenant identity always comes from the JWT token (token.sub
    realm). The endpoint validates that the two match before proceeding.
    """

    tenant_id: str
    control_set: str = "baseline"
    time_window: TimeWindow

    @field_validator("tenant_id")
    @classmethod
    def _validate_tenant_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("tenant_id must be a non-empty string.")
        return v.strip()

    @field_validator("control_set")
    @classmethod
    def _validate_control_set(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("control_set must be a non-empty string.")
        return v.strip()


class GenerateEvidencePackResponse(BaseModel):
    """Immediate (accepted) response for POST /v1/evidence-packs:generate."""

    pack_id: str
    tenant_id: str
    control_set: str
    time_window: dict
    status: str
    requested_by: str
    requested_at: str
    estimated_completion_seconds: int
    poll_url: str


class GetEvidencePackParams(BaseModel):
    """Query parameters for GET /v1/evidence-packs/{pack_id}."""

    include_items: bool = True
    include_validation_details: bool = False
