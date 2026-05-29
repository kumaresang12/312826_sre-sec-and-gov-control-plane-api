"""Pydantic models for waiver API request and response payloads.

Covers:
  - CreateWaiverRequest    — POST /v1/waivers body
  - WaiverScope            — reusable scope object
  - WaiverResponse         — full waiver representation
  - WaiverErrorResponse    — structured error envelope
  - ApprovalChainEntry     — single approval record
  - WaiverAuditTrailEntry  — immutable audit record
  - RenewWaiverRequest     — POST /v1/waivers/{waiver_id}:renew body
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class WaiverStatus(str, Enum):
    """Waiver lifecycle statuses (mirrors DB CHECK constraint)."""
    requested = "requested"
    approved = "approved"
    rejected = "rejected"
    cancelled = "cancelled"
    expired = "expired"


class ResourceType(str, Enum):
    """Allowed resource types for waiver scope."""
    connector = "connector"
    tool = "tool"
    product = "product"
    marketplace_asset = "marketplace_asset"
    export = "export"
    agent = "agent"
    model = "model"


class Classification(str, Enum):
    """Data classification levels."""
    public = "public"
    confidential = "confidential"
    restricted = "restricted"


# ---------------------------------------------------------------------------
# Reusable components
# ---------------------------------------------------------------------------

class WaiverScope(BaseModel):
    """Scope of a waiver — what resource/action/region it applies to.

    ``resource_type``, ``resource_id``, and ``action`` are always required.
    ``classification`` and ``region`` are optional refinements.
    No wildcards allowed in MVP.
    """
    resource_type: ResourceType = Field(
        ...,
        description="Type of resource the waiver applies to",
    )
    resource_id: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Specific resource identifier. No wildcards allowed in MVP.",
    )
    action: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="The denied action being waived",
    )
    classification: Optional[Classification] = Field(
        None,
        description="Data classification level. Optional.",
    )
    model_id: Optional[str] = Field(
        None,
        min_length=1,
        max_length=255,
        description="Optional model identifier for model-scoped product/agent waivers.",
    )
    usage_type: Optional[str] = Field(
        None,
        min_length=1,
        max_length=100,
        description="Optional usage type for model-scoped waivers.",
    )
    region: Optional[str] = Field(
        None,
        max_length=50,
        description="Region identifier. Optional.",
    )

    @field_validator("resource_id", "action", "model_id", "usage_type")
    @classmethod
    def _no_wildcards(cls, v: Optional[str]) -> Optional[str]:
        """MVP: no wildcard scopes."""
        if v is None:
            return None
        v = v.strip()
        if not v:
            raise ValueError("Value must not be blank")
        if "*" in v:
            raise ValueError("Wildcard scopes ('*') are not permitted in MVP")
        return v

    @model_validator(mode="after")
    def _validate_scope_shape(self) -> "WaiverScope":
        # model_id is only supported for product/agent
        if self.model_id and self.resource_type not in (ResourceType.product, ResourceType.agent):
            raise ValueError(
                "model_id is only supported when resource_type is 'product' or 'agent'"
            )

        # usage_type is only supported for model, product, agent
        if self.usage_type and self.resource_type not in (
            ResourceType.model,
            ResourceType.product,
            ResourceType.agent,
        ):
            raise ValueError(
                "usage_type is only supported when resource_type is 'model', 'product', or 'agent'"
            )

        # For product/agent, usage_type requires model_id
        if self.resource_type in (ResourceType.product, ResourceType.agent):
            if self.usage_type and not self.model_id:
                raise ValueError("model_id is required when usage_type is provided for product/agent waivers")

        return self


class ApprovalChainEntry(BaseModel):
    """Single entry in the waiver approval chain."""
    approver_id: str
    approved_at: datetime
    notes: Optional[str] = None
    evidence_refs: Optional[List[str]] = None


class WaiverAuditAction(str, Enum):
    """Allowed lifecycle action values for a waiver audit trail entry."""
    created = "created"
    approved = "approved"
    rejected = "rejected"
    cancelled = "cancelled"
    expired = "expired"
    renewed = "renewed"


class WaiverAuditTrailEntry(BaseModel):
    """Immutable audit record for a waiver lifecycle event."""
    audit_id: str
    action: WaiverAuditAction
    actor_id: str
    actor_role: Optional[str] = None
    timestamp: datetime
    details: Optional[Dict[str, Any]] = None


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------

class CreateWaiverRequest(BaseModel):
    """POST /v1/waivers request body."""

    model_config = ConfigDict(extra="forbid")

    scope: WaiverScope = Field(
        ...,
        description="Scope of the waiver — resource type, ID, action, and optional refinements",
    )
    justification: str = Field(
        ...,
        min_length=20,
        max_length=5000,
        description="Business justification for the waiver request (20-5000 chars)",
    )
    expires_at: datetime = Field(
        ...,
        description="When the waiver should expire (ISO 8601). Must be in the future and ≤ 90 days.",
    )
    evidence_refs: Optional[List[str]] = Field(
        None,
        max_length=20,
        description="Links to external evidence (risk assessments, tickets, etc.)",
    )
    metadata: Optional[Dict[str, Any]] = Field(
        None,
        description="Free-form metadata (max 10 KB serialised)",
    )

    @field_validator("expires_at", mode="before")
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
    def _validate_expiration(self) -> "CreateWaiverRequest":
        """Ensure expires_at is in the future and within 90 days."""
        now = datetime.now(timezone.utc)
        exp = self.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        else:
            exp = exp.astimezone(timezone.utc)

        if exp <= now:
            raise ValueError("Expiration date must be in the future")
        max_expiry = now + timedelta(days=90)
        if exp > max_expiry:
            raise ValueError(
                "Expiration date must be no more than 90 days from now"
            )
        return self

    @field_validator("evidence_refs")
    @classmethod
    def _validate_evidence_refs(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if v is not None:
            for ref in v:
                if len(ref) > 2048:
                    raise ValueError("Each evidence_ref must be ≤ 2048 characters")
        return v

    @field_validator("metadata")
    @classmethod
    def _validate_metadata_size(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if v is not None:
            serialised = json.dumps(v)
            if len(serialised.encode("utf-8")) > 10240:
                raise ValueError("metadata must be ≤ 10 KB when serialised as JSON")
        return v


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------

class WaiverResponse(BaseModel):
    """Full waiver representation returned from GET/POST endpoints."""

    model_config = ConfigDict(from_attributes=True)

    waiver_id: str
    tenant_id: str
    scope: WaiverScope
    justification: str
    status: WaiverStatus
    requested_by: str
    requested_at: datetime
    expires_at: datetime
    evidence_refs: Optional[List[str]] = None
    approval_chain: List[ApprovalChainEntry] = Field(default_factory=list)
    parent_waiver_id: Optional[str] = None
    renewal_count: int = 0
    metadata: Optional[Dict[str, Any]] = None
    audit_trail: Optional[List[WaiverAuditTrailEntry]] = None
    created_at: datetime
    updated_at: datetime


class WaiverErrorDetail(BaseModel):
    """Structured error detail inside the error envelope."""
    code: str
    message: str
    details: Optional[List[Any]] = Field(default_factory=list)
    trace_id: Optional[str] = None


class WaiverErrorResponse(BaseModel):
    """Standard error envelope for waiver endpoints."""
    error: WaiverErrorDetail



class ApproveWaiverRequest(BaseModel):
    """POST /v1/waivers/{waiver_id}:approve request body."""

    model_config = ConfigDict(extra="forbid")

    evidence_refs: List[str] = Field(
        ...,
        min_length=1,
        max_length=20,
        description="Links to evidence supporting approval (risk assessments, tickets, etc.). At least one required.",
    )
    notes: Optional[str] = Field(
        None,
        max_length=2000,
        description="Optional notes from the approver",
    )

    @field_validator("evidence_refs")
    @classmethod
    def _validate_evidence_refs(cls, v: List[str]) -> List[str]:
        for ref in v:
            if len(ref) > 2048:
                raise ValueError("Each evidence_ref must be ≤ 2048 characters")
            if not ref.strip():
                raise ValueError("evidence_refs must not contain blank entries")
        return v


class RejectWaiverRequest(BaseModel):
    """POST /v1/waivers/{waiver_id}:reject request body."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(
        ...,
        min_length=10,
        max_length=2000,
        description="Reason for rejecting the waiver request (10-2000 chars)",
    )
    notes: Optional[str] = Field(
        None,
        max_length=2000,
        description="Optional additional notes from the reviewer",
    )


class RenewWaiverRequest(BaseModel):
    """POST /v1/waivers/{waiver_id}:renew request body.

    Creates a renewal request for an existing approved waiver.
    The original waiver remains approved while the renewal goes through
    the standard approval workflow.

    Security: Only callers with the tenant-admin or equivalent role may
    submit renewal requests.  The expiration must be in the future and
    no more than 90 days from now (enforced here so the error surfaces
    before the request reaches the service layer).
    """

    model_config = ConfigDict(extra="forbid")

    justification: str = Field(
        ...,
        min_length=20,
        max_length=5000,
        description="Business justification for the renewal request (20-5000 chars)",
    )
    expires_at: datetime = Field(
        ...,
        description="New expiration date (ISO 8601). Must be in the future and ≤ 90 days from now.",
    )
    evidence_refs: Optional[List[str]] = Field(
        None,
        max_length=20,
        description="Links to evidence supporting the renewal (max 20 items)",
    )

    @field_validator("expires_at", mode="before")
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
    def _validate_expiration(self) -> "RenewWaiverRequest":
        """Ensure expires_at is in the future and ≤ 90 days from now."""
        now = datetime.now(timezone.utc)
        exp = self.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        else:
            exp = exp.astimezone(timezone.utc)
        if exp <= now:
            raise ValueError("expires_at must be in the future")
        if exp > now + timedelta(days=90):
            raise ValueError("expires_at must be no more than 90 days from now")
        return self

    @field_validator("evidence_refs")
    @classmethod
    def _validate_evidence_refs(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        """Validate each evidence reference URL does not exceed 2 048 characters."""
        if v is not None:
            for ref in v:
                if len(ref) > 2048:
                    raise ValueError("Each evidence_ref must be ≤ 2048 characters")
                if not ref.strip():
                    raise ValueError("evidence_refs must not contain blank entries")
        return v


# ---------------------------------------------------------------------------
# Summary schema (search results — no justification, no audit_trail)
# ---------------------------------------------------------------------------

class WaiverSummary(BaseModel):
    """Waiver representation returned from POST /v1/waivers:search.

    Excludes ``justification`` (full text) and ``audit_trail`` per the API
    contract. Use GET /v1/waivers/{waiver_id} for the complete record.
    """

    model_config = ConfigDict(from_attributes=True)

    waiver_id: str
    tenant_id: str
    scope: WaiverScope
    status: WaiverStatus
    requested_by: str
    requested_at: datetime
    expires_at: datetime
    evidence_refs: Optional[List[str]] = None
    approval_chain: List[ApprovalChainEntry] = Field(default_factory=list)
    parent_waiver_id: Optional[str] = None
    renewal_count: int = 0
    metadata: Optional[Dict[str, Any]] = None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Search schemas
# ---------------------------------------------------------------------------

class WaiverSortField(str, Enum):
    """Allowed sort fields for waiver search."""
    created_at = "created_at"
    requested_at = "requested_at"
    expires_at = "expires_at"
    updated_at = "updated_at"


class WaiverSortOrder(str, Enum):
    """Sort order direction."""
    asc = "asc"
    desc = "desc"


class WaiverSearchFilters(BaseModel):
    """Filters for waiver search."""
    model_config = ConfigDict(extra="forbid")
    
    status: Optional[List[WaiverStatus]] = None
    resource_type: Optional[ResourceType] = None
    resource_id: Optional[str] = Field(None, max_length=255)
    action: Optional[str] = Field(None, max_length=100)
    model_id: Optional[str] = Field(None, max_length=255)
    usage_type: Optional[str] = Field(None, max_length=100)
    classification: Optional[Classification] = None
    region: Optional[str] = Field(None, max_length=50)
    requested_by: Optional[str] = None
    approved_by: Optional[str] = None
    expires_before: Optional[datetime] = None
    expires_after: Optional[datetime] = None
    created_after: Optional[datetime] = None
    created_before: Optional[datetime] = None
    parent_waiver_id: Optional[str] = None

    @field_validator("expires_before", "expires_after", "created_after", "created_before", mode="before")
    @classmethod
    def _coerce_z_suffix(cls, v: object) -> object:
        """Accept ISO-8601 strings with a literal 'Z' suffix."""
        if isinstance(v, str):
            text = v.strip()
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            return datetime.fromisoformat(text)
        return v


class WaiverSortConfig(BaseModel):
    """Sort configuration for waiver search."""
    model_config = ConfigDict(extra="forbid")
    
    field: WaiverSortField = WaiverSortField.created_at
    order: WaiverSortOrder = WaiverSortOrder.desc


class WaiverPaginationConfig(BaseModel):
    """Pagination configuration for waiver search."""
    model_config = ConfigDict(extra="forbid")
    
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=25, ge=1, le=100)


class SearchWaiversRequest(BaseModel):
    """Request body for POST /v1/waivers:search endpoint."""
    model_config = ConfigDict(extra="forbid")
    
    filters: WaiverSearchFilters = Field(default_factory=WaiverSearchFilters)
    sort: Optional[WaiverSortConfig] = None
    pagination: WaiverPaginationConfig = Field(default_factory=WaiverPaginationConfig)


class WaiverPagination(BaseModel):
    """Pagination metadata in response."""
    page: int
    page_size: int
    total_count: int
    total_pages: int


class SearchWaiversResponse(BaseModel):
    """Response for waiver search.

    Search results use ``WaiverSummary`` — ``justification`` and
    ``audit_trail`` are intentionally excluded per the API contract.
    Use GET /v1/waivers/{waiver_id} for complete details.
    """
    waivers: List[WaiverSummary]
    pagination: WaiverPagination


# ---------------------------------------------------------------------------
# Active waivers response models (GET /v1/waivers:active)
# ---------------------------------------------------------------------------

class ActiveWaiverScope(BaseModel):
    """Minimal scope included in active-waiver response."""
    tenant_id: str
    resource_type: str
    resource_id: str
    action: Optional[str] = None
    model_id: Optional[str] = None
    usage_type: Optional[str] = None
    classification: Optional[str] = None
    region: Optional[str] = None


class ActiveWaiverItem(BaseModel):
    """Single active waiver entry — minimal payload."""
    waiver_id: str
    scope: ActiveWaiverScope
    expires_at: datetime


class ActiveWaiversResponse(BaseModel):
    """Response body for GET /v1/waivers:active."""
    waivers: List[ActiveWaiverItem]
    count: int
    sync_timestamp: datetime
