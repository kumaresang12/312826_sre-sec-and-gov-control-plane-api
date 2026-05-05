"""
Waiver service — business logic for waiver lifecycle management.

This module contains the create_waiver operation.
Additional operations (approve, reject, cancel, renew, search) will be
added in subsequent stories.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional

from service.databaseService import DatabaseService, DatabaseServiceError
from service.waiverAuditService import emit_waiver_requested
from service.authorizationService import extract_realm_from_issuer
from app.config import get_config

logger = logging.getLogger(__name__)

# Table name — configurable via POSTGRES_TABLE_WAIVERS env var
WAIVERS_TABLE = get_config()["postgres"]["tables"]["waivers"]


class WaiverServiceError(Exception):
    """Generic waiver service error."""

    def __init__(self, message: str, code: str = "INTERNAL_ERROR"):
        self.message = message
        self.code = code
        super().__init__(message)


class WaiverDuplicateError(WaiverServiceError):
    """An active waiver with the same scope already exists."""

    def __init__(self, existing_waiver_id: str):
        self.existing_waiver_id = existing_waiver_id
        super().__init__(
            f"An active waiver with the same scope already exists: waiver_id={existing_waiver_id}",
            code="DUPLICATE_WAIVER",
        )


class WaiverForbiddenError(WaiverServiceError):
    """Caller lacks required role."""

    def __init__(self, message: str = "Caller does not have the required role for this operation"):
        super().__init__(message, code="FORBIDDEN")


class WaiverInvalidScopeError(WaiverServiceError):
    """Scope is malformed or uses disallowed values."""

    def __init__(self, message: str):
        super().__init__(message, code="INVALID_SCOPE")


class WaiverInvalidExpirationError(WaiverServiceError):
    """Expiration date is invalid."""

    def __init__(self, message: str):
        super().__init__(message, code="INVALID_EXPIRATION")


class WaiverNotFoundError(WaiverServiceError):
    """No waiver found for the given ID and tenant."""

    def __init__(self, waiver_id: str):
        self.waiver_id = waiver_id
        super().__init__(
            f"Waiver not found: waiver_id={waiver_id}",
            code="WAIVER_NOT_FOUND",
        )


def _row_to_response(row: dict) -> dict:
    """Convert a raw DB row dict into a WaiverResponse-compatible dict.

    Reconstructs the nested ``scope`` object from the flat DB columns and
    normalises all datetime/UUID values to strings for JSON serialisation.
    """
    scope: dict = {
        "resource_type": row.get("scope_resource_type"),
        "resource_id": row.get("scope_resource_id"),
        "action": row.get("scope_action"),
    }
    if row.get("scope_classification"):
        scope["classification"] = row["scope_classification"]
    if row.get("scope_region"):
        scope["region"] = row["scope_region"]

    def _str(v: object) -> str | None:
        return str(v) if v is not None else None

    def _iso(v: object) -> str | None:
        if v is None:
            return None
        if hasattr(v, "isoformat"):
            return v.isoformat()
        return str(v)

    evidence_refs = row.get("evidence_refs") or []
    if not isinstance(evidence_refs, list):
        evidence_refs = list(evidence_refs)

    return {
        "waiver_id": _str(row.get("waiver_id")),
        "tenant_id": row.get("tenant_id"),
        "scope": scope,
        "justification": row.get("justification"),
        "status": row.get("status"),
        "requested_by": _str(row.get("requested_by")),
        "requested_at": _iso(row.get("requested_at")),
        "expires_at": _iso(row.get("expires_at")),
        "evidence_refs": evidence_refs,
        "approval_chain": [],
        "parent_waiver_id": _str(row.get("parent_waiver_id")),
        "renewal_count": row.get("renewal_count", 0),
        "metadata": row.get("metadata"),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


def _row_to_summary(row: dict) -> dict:
    """Convert a raw DB row to a WaiverSummary-compatible dict.

    Identical to _row_to_response but omits ``justification`` and
    ``audit_trail``, enforcing the API contract that search results do not
    expose full justification text.  Use get_waiver_by_id for the complete
    record.
    """
    result = _row_to_response(row)
    result.pop("justification", None)
    return result


def _extract_tenant_id(token_payload: Dict[str, Any]) -> str:
    """Extract tenant_id from JWT issuer claim."""
    issuer = token_payload.get("iss", "")
    tenant_id = extract_realm_from_issuer(issuer)
    if not tenant_id or tenant_id == "unknown":
        raise WaiverServiceError("Cannot determine tenant from token", code="UNAUTHORIZED")
    return tenant_id


def _extract_user_id(token_payload: Dict[str, Any]) -> str:
    """Extract user identifier from JWT."""
    user_id = token_payload.get("sub") or token_payload.get("preferred_username")
    if not user_id:
        raise WaiverServiceError("Cannot determine user from token", code="UNAUTHORIZED")
    return user_id


async def check_duplicate_waiver(
    db: DatabaseService,
    tenant_id: str,
    scope: Dict[str, Any],
) -> None:
    """Check if a waiver with the same scope in a non-terminal status exists.

    Non-terminal statuses: requested, approved.
    Raises WaiverDuplicateError if a match is found.
    """
    # Non-terminal statuses — waivers that are still active or pending
    non_terminal_statuses = ["requested", "approved"]
    filters = [
        {"field": "tenant_id", "value": tenant_id},
        {"field": "scope_resource_type", "value": scope["resource_type"]},
        {"field": "scope_resource_id", "value": scope["resource_id"]},
        {"field": "scope_action", "value": scope["action"]},
    ]
    # Optional scope refinements
    if scope.get("classification"):
        filters.append({"field": "scope_classification", "value": scope["classification"]})
    if scope.get("region"):
        filters.append({"field": "scope_region", "value": scope["region"]})

    try:
        existing = await db.find(table=WAIVERS_TABLE, filters=filters, limit=10)
    except DatabaseServiceError:
        logger.warning("Failed to check for duplicate waivers — proceeding with creation")
        return

    if existing:
        # Filter to non-terminal statuses in application layer
        active = [r for r in existing if r.get("status") in non_terminal_statuses]
        if active:
            existing_id = str(active[0].get("id", active[0].get("waiver_id", "unknown")))
            raise WaiverDuplicateError(existing_id)


async def create_waiver(
    db: DatabaseService,
    token_payload: Dict[str, Any],
    scope: Dict[str, Any],
    justification: str,
    expires_at: datetime,
    evidence_refs: Optional[List[str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    trace_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a new waiver request.

    Steps:
        1. Verify caller roles
        2. Extract tenant_id and user_id from JWT
        3. Check for duplicate active waivers
        4. Persist to database
        5. Emit waiver.requested audit event
        6. Return waiver response

    Returns:
        Dict matching the WaiverResponse schema.

    Raises:
        WaiverForbiddenError: Caller lacks required role.
        WaiverDuplicateError: Active waiver with same scope exists.
        WaiverServiceError: DB or other internal error.
    """
    # 1. Extract identity (role verification is handled by OPA via authorize_request)
    tenant_id = _extract_tenant_id(token_payload)
    user_id = _extract_user_id(token_payload)

    # 2. Check for duplicates
    await check_duplicate_waiver(db, tenant_id, scope)

    # 3. Build the waiver row
    waiver_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    # Normalise expires_at to UTC ISO string
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    else:
        expires_at = expires_at.astimezone(timezone.utc)
    expires_at_iso = expires_at.isoformat()

    # Calculate max_duration_days as ceiling of actual duration
    import math
    duration_seconds = (expires_at - now).total_seconds()
    max_duration_days = max(math.ceil(duration_seconds / 86400), 1)

    row = {
        "waiver_id": uuid.UUID(waiver_id),
        "tenant_id": tenant_id,
        "scope_resource_type": scope["resource_type"],
        "scope_resource_id": scope["resource_id"],
        "scope_action": scope["action"],
        "scope_classification": scope.get("classification"),
        "scope_region": scope.get("region"),
        "justification": justification,
        "status": "requested",
        "requested_by": user_id,
        "requested_at": now,
        "expires_at": expires_at,
        "max_duration_days": max_duration_days,
        "evidence_refs": evidence_refs or [],
        "parent_waiver_id": None,
        "renewal_count": 0,
        "created_at": now,
        "updated_at": now,
        "version": 1,
    }

    try:
        await db.insert(table=WAIVERS_TABLE, row=row)
    except DatabaseServiceError as exc:
        logger.error("Failed to insert waiver: %s", exc)
        raise WaiverServiceError(
            "Failed to create waiver request",
            code="INTERNAL_ERROR",
        ) from exc

    # 5. Emit audit event (fire-and-forget)
    try:
        emit_waiver_requested(
            waiver_id=waiver_id,
            scope=scope,
            justification=justification,
            expires_at=expires_at_iso,
            evidence_refs=evidence_refs,
            metadata=metadata,
            token_payload=token_payload,
            tenant_id=tenant_id,
            trace_id=trace_id,
            request_id=request_id,
        )
    except Exception as exc:
        logger.warning("Failed to emit waiver.requested audit event: %s", exc)

    # 6. Build response
    return {
        "waiver_id": waiver_id,
        "tenant_id": tenant_id,
        "scope": scope,
        "justification": justification,
        "status": "requested",
        "requested_by": user_id,
        "requested_at": now_iso,
        "expires_at": expires_at_iso,
        "evidence_refs": evidence_refs or [],
        "approval_chain": [],
        "parent_waiver_id": None,
        "renewal_count": 0,
        "metadata": metadata,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
